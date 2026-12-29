"""The game's sky HDRIs: which materials count, their names, and the cached extraction."""

import json
import os
import struct
from pathlib import Path

import pytest

from core import cache, download, hdri
from core.converter import Converter, find_cli

REAL_SKYBOX = [
    "materials/skybox/convoy_sky.vmat_c",
    "materials/skybox/cs_italy_s2_skybox_2.vmat_c",
    "materials/skybox/cs_italy_s2_skybox_2_fog.vmat_c",
    "materials/skybox/cs_italy_s2_skybox_2_lighting.vmat_c",
    "materials/skybox/cs_office_45_0.vmat_c",
    "materials/skybox/hr_dust_ground_sand_skybox.vmat_c",
    "materials/skybox/light_test_sky_default.vmat_c",
    "materials/skybox/light_test_sky_sunset_light.vmat_c",
    "materials/skybox/overpass_airplane_001.vmat_c",
    "materials/skybox/rush_cloudy_01a.vmat_c",
    "materials/skybox/sky_ar_baggage_01.vmat_c",
    "materials/skybox/sky_black.vmat_c",
    "materials/skybox/sky_cbble_sunset.vmat_c",
    "materials/skybox/sky_cs15_daylight01_hdr.vmat_c",
    "materials/skybox/sky_csgo_cloudy01.vmat_c",
    "materials/skybox/sky_de_annubis.vmat_c",
    "materials/skybox/sky_de_dust2.vmat_c",
    "materials/skybox/sky_de_dust2vmat.vmat_c",
    "materials/skybox/sky_de_mirage.vmat_c",
    "materials/skybox/sky_de_nuke.vmat_c",
    "materials/skybox/sky_de_overpass_01.vmat_c",
    "materials/skybox/sky_de_train03.vmat_c",
    "materials/skybox/sky_de_vertigo.vmat_c",
    "materials/skybox/sky_hr_aztec_02.vmat_c",
    "materials/skybox/sky_hr_aztec_02_lighting.vmat_c",
    "materials/skybox/sky_hr_aztec_02_v1.vmat_c",
    "materials/skybox/sky_overcast_01.vmat_c",
    "materials/skybox/sky_rain_night_01.vmat_c",
    "materials/skybox/skymodel_hosekwilkie_ref/skymodel_hosekwilkie_elevation_55_0.vmat_c",
    "materials/skybox/skymodel_hosekwilkie_ref/skymodel_hosekwilkie_elevation_65_0.vmat_c",
    "materials/skybox/test/s2_de_inferno_sky01.vmat_c",
]

MIRAGE_DUMP = """
[1/1] materials/skybox/sky_de_mirage.vmat_c
\tResource Type: Material [Version 1] [Header Version: 12]
\tFile Size: 2076 bytes


--- Resource External Refs: ---
\tId:               Resource Name:
\t0EE5DE0561F55852  materials/skybox/sky_de_mirage_exr_71e5f2a1.vtex


--- Resource Blocks: Count 4 ---
\t-- Block: RERL  Size: 73     bytes [Offset:     64]
\t-- Block: RED2  Size: 1090   bytes [Offset:    144]
\t-- Block: DATA  Size: 522    bytes [Offset:   1248]
\t-- Block: INSG  Size: 300    bytes [Offset:   1776]


--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
\tm_materialName = "materials/skybox/sky_de_mirage.vmat"
\tm_shaderName = "sky.vfx"
\tm_intParams = [  ]
\tm_floatParams =
\t[
\t\t{
\t\t\tm_name = "g_flBrightnessExposureBias"
\t\t\tm_flValue = 0.5
\t\t},
\t]
\tm_vectorParams = [  ]
\tm_textureParams =
\t[
\t\t{
\t\t\tm_name = "g_tSkyTexture"
\t\t\tm_pValue = resource:"materials/skybox/sky_de_mirage_exr_71e5f2a1.vtex"
\t\t},
\t]
\tm_dynamicParams = [  ]
\tm_dynamicTextureParams = [  ]
\tm_intAttributes = [  ]
\tm_floatAttributes = [  ]
\tm_vectorAttributes = [  ]
\tm_textureAttributes = [  ]
\tm_stringAttributes = [  ]
\tm_renderAttributesUsed = [  ]
}
"""

NO_TEXTURE_DUMP = MIRAGE_DUMP.replace("g_tSkyTexture", "g_tSomethingElse")


def exr_header(width: int = 2048, height: int = 1024) -> bytes:
    """The smallest bytes `hdri.exr_size` accepts: magic, version and a dataWindow."""
    header = b""
    for name, kind, payload in (
        (b"dataWindow", b"box2i", struct.pack("<4i", 0, 0, width - 1, height - 1)),
        (b"pixelAspectRatio", b"float", struct.pack("<f", 1.0)),
    ):
        header += name + b"\0" + kind + b"\0" + struct.pack("<i", len(payload)) + payload
    return struct.pack("<I", hdri.EXR_MAGIC) + struct.pack("<I", 2) + header + b"\0"


class FakeConverter:
    """Stands in for Source2Viewer-CLI, counting what it is asked for."""

    def __init__(self, dump_text: str = MIRAGE_DUMP, width: int = 2048, height: int = 1024, listing=None):
        self.dump_text = dump_text
        self.width = width
        self.height = height
        self.listing = listing
        self.dumps = 0
        self.exports = 0

    def dump(self, package, path):
        self.dumps += 1
        return self.dump_text

    def export_texture(self, package, path, out_dir, suffix=".png", raw=False):
        self.exports += 1
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / (Path(path).stem + suffix)
        target.write_bytes(exr_header(self.width, self.height))
        return target

    def list_package(self, package, path_filter="", extensions=""):
        assert self.listing is not None, "this call should not need the package"
        return [type("Entry", (), {"path": path})() for path in self.listing]


def box(path: str) -> hdri.Skybox:
    skies = hdri.catalogue([path])
    assert len(skies) == 1
    return skies[0]


def test_catalogue_lists_the_real_skies_with_clean_names():
    skies = {sky.key: sky for sky in hdri.catalogue(REAL_SKYBOX)}
    assert skies["dust2"].label == "Dust II"
    assert skies["mirage"].label == "Mirage"
    assert skies["inferno"].label == "Inferno"
    assert skies["nuke"].label == "Nuke"
    assert skies["overpass"].label == "Overpass"
    assert skies["train"].label == "Train"
    assert skies["ancient"].label == "Ancient"
    assert skies["anubis"].label == "Anubis"
    assert skies["vertigo"].label == "Vertigo"
    assert skies["italy"].label == "Italy"
    assert skies["office"].label == "Office"
    assert skies["baggage"].label == "Baggage"
    assert skies["cobblestone"].label == "Cobblestone"
    assert skies["rain_night"].label == "Rain Night"
    # The material de_train actually names, and the older Train sky.
    assert skies["train"].material == "materials/skybox/sky_overcast_01.vmat"
    assert skies["train_alt"].material == "materials/skybox/sky_de_train03.vmat"
    assert skies["inferno"].material == "materials/skybox/test/s2_de_inferno_sky01.vmat"
    assert skies["ancient"].material == "materials/skybox/sky_hr_aztec_02_lighting.vmat"
    assert skies["train"].map == "de_train"
    assert skies["rain_night"].map == ""


def test_catalogue_drops_props_black_skies_tests_and_cube_maps():
    keys = {sky.key for sky in hdri.catalogue(REAL_SKYBOX)}
    materials = {sky.material for sky in hdri.catalogue(REAL_SKYBOX)}
    for dropped in (
        "materials/skybox/sky_black.vmat",
        "materials/skybox/overpass_airplane_001.vmat",
        "materials/skybox/hr_dust_ground_sand_skybox.vmat",
        "materials/skybox/sky_de_dust2vmat.vmat",
        "materials/skybox/cs_italy_s2_skybox_2_fog.vmat",
        "materials/skybox/light_test_sky_default.vmat",
        "materials/skybox/sky_csgo_cloudy01.vmat",
        "materials/skybox/sky_cs15_daylight01_hdr.vmat",
    ):
        assert dropped not in materials
    assert not [sky for sky in materials if "skymodel" in sky]
    assert not [key for key in keys if "black" in key or "airplane" in key]
    assert len(keys) == 20


def test_catalogue_is_ordered_with_unique_keys():
    skies = hdri.catalogue(
        REAL_SKYBOX
        + ["materials/de_cache/sky/de_cache_sky_001.vmat_c"]
        + ["materials/skybox/sky_zeta_test.vmat_c", "materials/skybox/sky_alpha_test.vmat_c"]
    )
    keys = [sky.key for sky in skies]
    assert len(keys) == len(set(keys))
    assert all(key == key.lower() and " " not in key for key in keys)
    named = [sky.key for sky in skies if sky.key in {entry[0] for entry in hdri.SKY_NAMES + hdri.MAP_SKY_NAMES}]
    assert named == [entry[0] for entry in hdri.SKY_NAMES + hdri.MAP_SKY_NAMES]
    # Unknown skies follow the named ones, alphabetically.
    assert [sky.label for sky in skies[len(named) :]] == ["Alpha Test", "Zeta Test"]


def test_catalogue_names_a_sky_it_has_not_seen_before():
    sky = box("materials/skybox/sky_dusty_new_01.vmat_c")
    assert sky.key == "dusty_new_01"
    assert sky.label == "Dusty New 01"
    assert sky.map == ""
    twin = hdri.catalogue(["materials/skybox/sky_dusty_new_01.vmat_c", "materials/skybox/sky_dusty_new_01.vmat"])
    assert {item.key for item in twin} == {"dusty_new_01"}


def test_catalogue_accepts_windows_paths_and_any_extension():
    assert hdri.normalize_material("materials\\skybox\\sky_de_dust2.vmat_c") == "materials/skybox/sky_de_dust2.vmat"
    assert box("materials\\skybox\\sky_de_dust2.vmat_c").label == "Dust II"
    assert hdri.catalogue(["materials/skybox/sky_de_dust2.vtex_c"]) == []
    assert hdri.catalogue(["materials/models/props/chair.vmat_c"]) == []


def test_map_skies_outside_the_skybox_folder_are_listed():
    sky = box("materials/de_cache/sky/de_cache_sky_001.vmat_c")
    assert sky.key == "cache"
    assert sky.label == "Cache"
    assert sky.map == "de_cache"
    # Anything else outside the two skybox folders is not a sky.
    assert hdri.catalogue(["materials/de_cache/concrete/wall.vmat_c"]) == []


def test_label_for_map_uses_the_clean_name_and_falls_back_to_the_map():
    assert hdri.label_for_map("de_dust2") == "Dust II"
    assert hdri.label_for_map("de_dust2_vanity") == "Dust II"
    assert hdri.label_for_map("de_cache") == "Cache"
    assert hdri.label_for_map("de_poseidon") == "de_poseidon"


def test_key_for_material_matches_names_and_suffixes():
    assert hdri.key_for_material("materials/skybox/sky_rain_night_01.vmat") == "rain_night"
    assert hdri.key_for_material("materials/skybox/sky_rain_night_01.vmat_c") == "rain_night"
    assert hdri.key_for_material("materials\\skybox\\sky_de_nuke.vmat") == "nuke"
    assert hdri.key_for_material("materials/skybox/sky_black.vmat") == ""


def test_default_strength_uses_the_materials_own_exposure():
    assert hdri.default_strength(0.0) == pytest.approx(1.0)
    assert hdri.default_strength(1.0) == pytest.approx(2.0)
    assert hdri.default_strength(-1.0) == pytest.approx(0.5)


def test_exr_size_reads_the_data_window(tmp_path):
    path = tmp_path / "sky.exr"
    path.write_bytes(exr_header(4096, 2048))
    assert hdri.exr_size(path) == (4096, 2048)
    path.write_bytes(b"not an exr at all")
    assert hdri.exr_size(path) is None
    assert hdri.exr_size(tmp_path / "missing.exr") is None


def test_extract_exports_the_texture_and_describes_the_sky(tmp_path):
    skybox = box("materials/skybox/sky_de_mirage.vmat_c")
    converter = FakeConverter()
    sky = hdri.extract(converter, Path("pak01_dir.vpk"), skybox, tmp_path / "hdri" / "mirage")
    assert converter.dumps == 1 and converter.exports == 1
    assert sky.key == "mirage"
    assert sky.label == "Mirage"
    assert sky.material == "materials/skybox/sky_de_mirage.vmat"
    assert sky.texture == "materials/skybox/sky_de_mirage_exr_71e5f2a1.vtex"
    assert sky.exposure_bias == pytest.approx(0.5)
    assert sky.strength == pytest.approx(2.0 ** 0.5)
    assert sky.rotation == pytest.approx(-90.0)
    assert sky.is_equirectangular
    assert Path(sky.file).is_file()
    assert Path(sky.file).parent == tmp_path / "hdri" / "mirage"
    manifest = json.loads((tmp_path / "hdri" / "mirage" / hdri.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["version"] == hdri.EXTRACT_VERSION


def test_extract_is_instant_the_second_time(tmp_path):
    skybox = box("materials/skybox/sky_de_mirage.vmat_c")
    folder = tmp_path / "mirage"
    first = hdri.extract(FakeConverter(), Path("pak01_dir.vpk"), skybox, folder)
    lazy = FakeConverter()
    lazy.dump = lambda *args, **kwargs: pytest.fail("the converter was started again")
    lazy.export_texture = lambda *args, **kwargs: pytest.fail("the texture was exported again")
    second = hdri.extract(lazy, Path("pak01_dir.vpk"), skybox, folder)
    assert second == first


def test_extract_rejects_a_material_without_a_sky_texture(tmp_path):
    skybox = box("materials/skybox/sky_de_mirage.vmat_c")
    with pytest.raises(hdri.SkyError, match="equirectangular"):
        hdri.extract(FakeConverter(NO_TEXTURE_DUMP), Path("pak01_dir.vpk"), skybox, tmp_path / "mirage")


def test_extract_rejects_an_image_that_is_not_two_by_one(tmp_path):
    skybox = box("materials/skybox/sky_de_mirage.vmat_c")
    square = FakeConverter(width=1024, height=1024)
    with pytest.raises(hdri.SkyError, match="not a 2:1"):
        hdri.extract(square, Path("pak01_dir.vpk"), skybox, tmp_path / "mirage")


def test_catalogue_is_cached_on_disk(tmp_path):
    folder = tmp_path / "hdri"
    first = hdri.available(folder, FakeConverter(listing=REAL_SKYBOX), Path("pak01_dir.vpk"))
    assert len(first) == 21
    assert "cache" in {sky.key for sky in first}
    assert (folder / hdri.CATALOGUE_NAME).is_file()
    lazy = FakeConverter()
    lazy.list_package = lambda *args, **kwargs: pytest.fail("the package was listed again")
    assert hdri.available(folder, lazy, Path("pak01_dir.vpk")) == first


def test_the_map_specific_skies_are_added_to_every_catalogue(tmp_path):
    skies = hdri.available(tmp_path / "hdri", FakeConverter(listing=REAL_SKYBOX), Path("pak01_dir.vpk"))
    cache = next(sky for sky in skies if sky.key == "cache")
    assert cache.material == "materials/de_cache/sky/de_cache_sky_001.vmat"
    assert cache.map == "de_cache"


def test_a_catalogue_from_an_older_version_is_ignored(tmp_path):
    folder = tmp_path / "hdri"
    folder.mkdir()
    (folder / hdri.CATALOGUE_NAME).write_text(json.dumps({"version": 0, "skies": []}), encoding="utf-8")
    converter = FakeConverter(listing=REAL_SKYBOX)
    assert len(hdri.available(folder, converter, Path("pak01_dir.vpk"))) == 21
    assert converter.list_package is not None


GAME = Path(r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\csgo")
REAL_PACKAGES = [GAME / "pak01_dir.vpk", GAME / "csgo" / "pak01_dir.vpk"]


def real_cli() -> Path | None:
    """The converter this machine has, from the environment or the add-on's cache."""
    return find_cli(os.environ.get("CS2RIG_S2V_CLI")) or download.installed_cli(cache.default_cache_root() / "tools")


@pytest.mark.skipif(
    not any(package.is_file() for package in REAL_PACKAGES) or real_cli() is None,
    reason="the game files and the converter are not on this machine",
)
def test_the_real_game_lists_its_skies_and_names_them():
    package = next(package for package in REAL_PACKAGES if package.is_file())
    skies = {sky.key: sky for sky in hdri.catalogue_from_package(Converter(real_cli()), package)}
    assert {"dust2", "mirage", "inferno", "nuke", "overpass", "train", "ancient", "anubis", "vertigo", "cache"} <= set(skies)
    assert skies["dust2"].material == "materials/skybox/sky_de_dust2.vmat"
    assert skies["cache"].material == "materials/de_cache/sky/de_cache_sky_001.vmat"
    assert skies["nuke"].label == "Nuke"
    assert "sky_black" not in skies
    # Direct equirectangular EXRs in pak01_dir.vpk should also be discovered.
    assert {entry[0] for entry in hdri.DIRECT_HDRIS} <= set(skies)


def hdr_bytes(width: int = 2048, height: int = 1024, orientation: str = "-Y {h} +X {w}") -> bytes:
    """Minimal valid Radiance .hdr header for testing `hdri.hdr_size`."""
    res = orientation.format(w=width, h=height).encode("ascii")
    return b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n" + res + b"\n\x00\x00\x00\x00"


def test_cache_exposes_studio_and_hdri_paths(tmp_path):
    c = cache.Cache(tmp_path, "1.42.0.1", "abc12345")
    assert c.studio_presets_file == tmp_path / "studio_presets.json"
    assert c.user_hdri_dir == tmp_path / "hdri"
    assert c.hdri_thumb_dir == c.version_dir / "hdri_thumbs"


def test_all_named_skies_have_valid_categories():
    skies = hdri.catalogue(REAL_SKYBOX + ["materials/de_cache/sky/de_cache_sky_001.vmat_c"])
    by_key = {sky.key: sky for sky in skies}
    assert len(by_key) == 21
    for key, sky in by_key.items():
        assert sky.category in hdri.HDRI_CATEGORIES
        assert sky.category != "all"
        assert sky.source_kind == "material"
    assert by_key["dust2"].category == "competitive"
    assert by_key["cobblestone"].category == "sunset"
    assert by_key["train"].category == "overcast"
    assert by_key["rain_night"].category == "night"


def test_catalogue_discovers_direct_hdris_and_map_vpk_skies(tmp_path):
    direct_paths = [entry[2] for entry in hdri.DIRECT_HDRIS]
    maps_dir = tmp_path / "maps"
    maps_dir.mkdir()
    (maps_dir / "ar_pool_day.vpk").write_bytes(b"")

    skies = hdri.catalogue(REAL_SKYBOX + direct_paths, maps_dir=maps_dir)
    by_key = {sky.key: sky for sky in skies}

    for key, label, tex_path, category, _bias in hdri.DIRECT_HDRIS:
        assert key in by_key
        item = by_key[key]
        assert item.label == label
        assert item.source_kind == "texture"
        assert item.texture == tex_path
        assert item.material == ""
        assert item.category == category

    assert "pool_day" in by_key
    assert by_key["pool_day"].package == "maps/ar_pool_day.vpk"
    assert by_key["pool_day"].source_kind == "material"
    assert by_key["pool_day"].map == "ar_pool_day"


def test_scan_custom_hdris_finds_exr_and_hdr_files_and_deduplicates_keys(tmp_path):
    assert hdri.scan_custom_hdris(None) == []
    assert hdri.scan_custom_hdris(tmp_path / "missing") == []

    folder = tmp_path / "user_hdri"
    folder.mkdir()
    (folder / "Studio Soft.EXR").write_bytes(exr_header(1024, 512))
    (folder / "studio_soft.hdr").write_bytes(hdr_bytes(2048, 1024))
    (folder / "notes.txt").write_text("ignored", encoding="utf-8")
    (folder / "subdir.exr").mkdir()

    found = hdri.scan_custom_hdris(folder)
    assert len(found) == 2
    assert all(item.category == "custom" and item.source_kind == "file" for item in found)
    assert len({item.key for item in found}) == 2
    assert found[0].key == "custom_studio_soft"
    assert found[1].key == "custom_studio_soft_2"


def test_hdr_size_and_image_size_parse_radiance_and_exr(tmp_path):
    hdr_path = tmp_path / "test.hdr"
    hdr_path.write_bytes(hdr_bytes(2048, 1024))
    assert hdri.hdr_size(hdr_path) == (2048, 1024)
    assert hdri.image_size(hdr_path) == (2048, 1024)

    hdr_xy = tmp_path / "xy.hdr"
    hdr_xy.write_bytes(hdr_bytes(1024, 512, orientation="+X {w} -Y {h}"))
    assert hdri.hdr_size(hdr_xy) == (1024, 512)

    exr_path = tmp_path / "test.exr"
    exr_path.write_bytes(exr_header(4096, 2048))
    assert hdri.image_size(exr_path) == (4096, 2048)

    bad = tmp_path / "bad.hdr"
    bad.write_bytes(b"#?RADIANCE\n\nnot a resolution\n")
    assert hdri.hdr_size(bad) is None
    assert hdri.image_size(bad) is None
    assert hdri.hdr_size(tmp_path / "missing.hdr") is None


def test_temperature_tint_is_exact_at_6500k_and_shifts_warm_cool():
    assert hdri.temperature_tint(6500.0) == (1.0, 1.0, 1.0)
    assert hdri.temperature_tint(float("nan")) == (1.0, 1.0, 1.0)
    assert hdri.temperature_tint(float("inf")) == (1.0, 1.0, 1.0)

    warm = hdri.temperature_tint(3200.0)
    cool = hdri.temperature_tint(10000.0)
    assert warm[0] > warm[2]
    assert cool[2] > cool[0]
    assert all(c > 0.0 for c in warm + cool)
    # Clamping beyond range matches endpoints.
    assert hdri.temperature_tint(500.0) == hdri.temperature_tint(hdri.MIN_TEMPERATURE)
    assert hdri.temperature_tint(50000.0) == hdri.temperature_tint(hdri.MAX_TEMPERATURE)


def test_extract_direct_texture_hdri_and_cache(tmp_path):
    tex_path = hdri.DIRECT_HDRIS[0][2]
    skies = hdri.catalogue([tex_path])
    assert len(skies) == 1
    skybox = skies[0]

    converter = FakeConverter(width=2048, height=1024)
    folder = tmp_path / "hdri" / skybox.key
    sky = hdri.extract(converter, Path("pak01_dir.vpk"), skybox, folder)
    assert converter.dumps == 0
    assert converter.exports == 1
    assert sky.source_kind == "texture"
    assert sky.texture == tex_path
    assert sky.category == "inspect"
    assert sky.is_equirectangular

    lazy = FakeConverter()
    lazy.export_texture = lambda *a, **kw: pytest.fail("should read cached direct texture")
    assert hdri.extract(lazy, Path("pak01_dir.vpk"), skybox, folder) == sky


def test_extract_custom_file_hdri_and_errors(tmp_path):
    hdr_path = tmp_path / "custom.hdr"
    hdr_path.write_bytes(hdr_bytes(1024, 512))
    skybox = hdri.Skybox(
        key="custom_test",
        label="Custom Test",
        category="custom",
        source_kind="file",
        file_path=str(hdr_path),
    )
    sky = hdri.extract(FakeConverter(), Path("pak01_dir.vpk"), skybox, tmp_path / "unused")
    assert sky.source_kind == "file"
    assert sky.width == 1024 and sky.height == 512
    assert sky.rotation == 0.0 and sky.strength == 1.0
    assert not (tmp_path / "unused" / hdri.MANIFEST_NAME).exists()

    missing = hdri.Skybox(key="custom_missing", label="Missing", category="custom", source_kind="file", file_path=str(tmp_path / "nope.exr"))
    with pytest.raises(hdri.SkyError, match="not found"):
        hdri.extract(FakeConverter(), Path("pak01_dir.vpk"), missing, tmp_path / "unused")

    bad_path = tmp_path / "corrupt.exr"
    bad_path.write_bytes(b"garbage")
    bad = hdri.Skybox(key="custom_bad", label="Bad", category="custom", source_kind="file", file_path=str(bad_path))
    with pytest.raises(hdri.SkyError, match="readable"):
        hdri.extract(FakeConverter(), Path("pak01_dir.vpk"), bad, tmp_path / "unused")


def test_extract_map_vpk_sky_uses_game_csgo_dir(tmp_path):
    seen_packages = []

    class RecordingConverter(FakeConverter):
        def dump(self, package, path):
            seen_packages.append(Path(package))
            return super().dump(package, path)

        def export_texture(self, package, path, out_dir, suffix=".png", raw=False):
            seen_packages.append(Path(package))
            return super().export_texture(package, path, out_dir, suffix=suffix, raw=raw)

    skybox = hdri.Skybox(
        key="pool_day",
        label="Pool Day",
        material="materials/skybox/poolday_skybox.vmat",
        map="ar_pool_day",
        category="competitive",
        source_kind="material",
        package="maps/ar_pool_day.vpk",
    )
    csgo_dir = tmp_path / "game" / "csgo"
    sky = hdri.extract(
        RecordingConverter(),
        csgo_dir / "pak01_dir.vpk",
        skybox,
        tmp_path / "cache" / "pool_day",
        game_csgo_dir=csgo_dir,
    )
    assert sky.key == "pool_day"
    assert seen_packages == [csgo_dir / "maps" / "ar_pool_day.vpk", csgo_dir / "maps" / "ar_pool_day.vpk"]


def test_custom_hdri_key_matches_scan_slug(tmp_path):
    p = tmp_path / "My Studio (Warm).hdr"
    p.write_bytes(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 2 +X 4\n" + b"\x00" * 32)
    assert hdri.custom_hdri_key(p) == "custom_my_studio_warm"
    found = hdri.scan_custom_hdris(tmp_path)
    assert len(found) == 1
    assert found[0].key == hdri.custom_hdri_key(p)
