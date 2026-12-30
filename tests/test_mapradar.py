"""Pure-Python tests for core.mapradar (overview parsing, coordinate accuracy, layout & hit-testing)."""

from __future__ import annotations

import ast
import math
import struct
from dataclasses import dataclass
from pathlib import Path

import pytest

from core import maplights, mapradar, vpk

DUST2_OVERVIEW = r'''
"de_dust2"
{
	"material"	"overviews/de_dust2_v2"	// texture file
	"pos_x"		"-2476"	// upper left world coordinate
	"pos_y"		"3239"
	"scale"		"4.4"
	"rotate"	"1"
	"zoom"		"1.1"
	"CTSpawn_x"	"0.62"
	"CTSpawn_y"	"0.21"
	"TSpawn_x"	"0.39"
	"TSpawn_y"	"0.91"
	"bombA_x"	"0.80"
	"bombA_y"	"0.16"
	"bombB_x"	"0.21"
	"bombB_y"	"0.12"
}
'''

MIRAGE_OVERVIEW = r'''
"de_mirage"
{
	"material"	"overviews/de_mirage"
	"pos_x"		"-3230"
	"pos_y"		"1713"
	"scale"		"5.00"
	"rotate"	"0"
	"CTSpawn_x"	"0.28"
	"CTSpawn_y"	"0.70"
	"TSpawn_x"	"0.87"
	"TSpawn_y"	"0.36"
	"bombA_x"	"0.54"
	"bombA_y"	"0.76"
	"bombB_x"	"0.23"
	"bombB_y"	"0.28"
}
'''

NUKE_OVERVIEW = r'''
// HLTV overview description file for de_nuke.bsp
"de_nuke"
{
	"material"	"overviews/de_nuke"
	"pos_x"		"-3453"
	"pos_y"		"2887"
	"scale"		"7"
	"verticalsections"
	{
		"default"
		{
			"AltitudeMax" "10000"
			"AltitudeMin" "-495"
		}
		"lower"
		{
			"AltitudeMax" "-495"
			"AltitudeMin" "-10000"
		}
	}
	"CTSpawn_x"	"0.82"
	"CTSpawn_y"	"0.45"
	"TSpawn_x"	"0.19"
	"TSpawn_y"	"0.54"
}
'''


def _write_vpk(path: Path, entries: dict[str, bytes]) -> Path:
    grouped: dict[str, dict[str, list[tuple[str, bytes]]]] = {}
    for rel, payload in entries.items():
        norm = rel.replace("\\", "/").strip("/")
        folder, sep, filename = norm.rpartition("/")
        folder_key = folder if sep else " "
        stem, dot, ext = filename.rpartition(".")
        if dot and stem:
            ext_key = ext
        else:
            stem = filename
            ext_key = " "
        grouped.setdefault(ext_key, {}).setdefault(folder_key, []).append((stem, payload))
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
                    struct.pack("<IHHIIH", 0, 0, vpk.VPK_INLINE_ARCHIVE, offset, len(payload), vpk.VPK_ENTRY_TERMINATOR)
                )
            tree.append(0)
        tree.append(0)
    tree.append(0)
    header = struct.pack("<IIIIIII", vpk.VPK_MAGIC, 2, len(tree), len(data), 0, 0, 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + bytes(tree) + bytes(data))
    return path


def test_mapradar_has_zero_blender_or_numpy_imports():
    tree = ast.parse(Path(mapradar.__file__).read_text(encoding="utf-8"))
    forbidden = {"bpy", "bmesh", "mathutils", "numpy"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden), f"Forbidden imports in mapradar.py: {imported & forbidden}"


def test_parse_dust2_and_nuke_overviews():
    d2 = mapradar.parse_overview("de_dust2", DUST2_OVERVIEW)
    assert d2 is not None
    assert d2.pos_x == pytest.approx(-2476.0)
    assert d2.pos_y == pytest.approx(3239.0)
    assert d2.scale == pytest.approx(4.4)
    assert d2.rotate == 1
    assert d2.ct_spawn == pytest.approx((0.62, 0.21))
    assert d2.t_spawn == pytest.approx((0.39, 0.91))
    assert d2.bomb_a == pytest.approx((0.80, 0.16))
    assert d2.bomb_b == pytest.approx((0.21, 0.12))
    assert d2.lower_altitude is None
    assert not d2.has_lower

    nuke = mapradar.parse_overview(
        "de_nuke",
        NUKE_OVERVIEW,
        radar_vtex="panorama/images/overheadmaps/de_nuke_radar_psd.vtex_c",
        lower_radar_vtex="panorama/images/overheadmaps/de_nuke_lower_radar_psd.vtex_c",
    )
    assert nuke is not None
    assert nuke.lower_altitude == pytest.approx(-495.0)
    assert nuke.has_lower
    assert mapradar.level_for_source_z(nuke, -600.0) == mapradar.LEVEL_LOWER
    assert mapradar.level_for_source_z(nuke, 0.0) == mapradar.LEVEL_UPPER


def test_find_radar_vtex_prefers_psd_and_finds_lower():
    entries = [
        vpk.PackageEntry("panorama/images/overheadmaps/de_nuke_radar_tga.vtex_c", 10),
        vpk.PackageEntry("panorama/images/overheadmaps/de_nuke_radar_psd.vtex_c", 10),
        vpk.PackageEntry("panorama/images/overheadmaps/de_nuke_lower_radar_psd.vtex_c", 10),
        vpk.PackageEntry("panorama/images/overheadmaps/de_nuke_radar_spectate_tga.vtex_c", 10),
    ]
    prim, low = mapradar.find_radar_vtex(entries, "de_nuke")
    assert prim == "panorama/images/overheadmaps/de_nuke_radar_psd.vtex_c"
    assert low == "panorama/images/overheadmaps/de_nuke_lower_radar_psd.vtex_c"


def test_load_overview_reads_workshop_and_fallback_vpk(tmp_path):
    ws_pkg = _write_vpk(
        tmp_path / "ws.vpk",
        {
            "resource/overviews/de_custom.txt": MIRAGE_OVERVIEW.encode("utf-8"),
            "panorama/images/overheadmaps/de_custom_radar_tga.vtex_c": b"tex",
        },
    )
    loaded = mapradar.load_overview("de_custom", [ws_pkg])
    assert loaded is not None
    ov, pkg = loaded
    assert pkg == ws_pkg
    assert ov.pos_x == pytest.approx(-3230.0)
    assert ov.radar_vtex == "panorama/images/overheadmaps/de_custom_radar_tga.vtex_c"


def test_coordinate_transforms_exact_roundtrip_and_axis_match():
    d2 = mapradar.parse_overview("de_dust2", DUST2_OVERVIEW)
    mir = mapradar.parse_overview("de_mirage", MIRAGE_OVERVIEW)
    assert d2 is not None and mir is not None

    # Exact Source <-> UV <-> Blender round-trips across multiple positions.
    for ov in (d2, mir):
        for u, v in ((0.0, 0.0), (1.0, 1.0), (0.62, 0.21), (0.39, 0.91), (0.54, 0.76)):
            sx, sy = mapradar.radar_uv_to_source_xy(ov, u, v)
            u2, v2 = mapradar.source_xy_to_radar_uv(ov, sx, sy)
            assert (u2, v2) == pytest.approx((u, v), abs=1e-9)

            bx, by = mapradar.radar_uv_to_blender_xy(ov, u, v)
            # Must match maplights.blender_position: (sy, -sx, sz) * 0.0254
            exp_bx, exp_by, _ = maplights.blender_position((sx, sy, 0.0))
            assert (bx, by) == pytest.approx((exp_bx, exp_by), abs=1e-9)

            u3, v3 = mapradar.blender_xy_to_radar_uv(ov, bx, by)
            assert (u3, v3) == pytest.approx((u, v), abs=1e-9)


def test_drag_box_to_crop_computes_center_and_clamped_radius():
    mir = mapradar.parse_overview("de_mirage", MIRAGE_OVERVIEW)
    assert mir is not None
    # 0.20 UV span on Mirage (scale=5.0 -> 5120 Source units = 130.048m total; 0.20 span = 26.0096m -> radius ~13.0m)
    (cx, cy), radius = mapradar.drag_box_to_crop(mir, (0.4, 0.4), (0.6, 0.6))
    exp_cx, exp_cy = mapradar.radar_uv_to_blender_xy(mir, 0.5, 0.5)
    assert (cx, cy) == pytest.approx((exp_cx, exp_cy), abs=1e-6)
    assert radius == pytest.approx(0.1 * 1024.0 * 5.0 * maplights.UNIT, abs=1e-4)

    # Tiny drag box clamps to minimum crop radius (5m).
    _, tiny_r = mapradar.drag_box_to_crop(mir, (0.50, 0.50), (0.501, 0.501))
    assert tiny_r == pytest.approx(5.0)


def test_layout_screen_uv_and_hit_testing():
    lay = mapradar.layout(1280.0, 800.0, 1.0, has_lower=True)
    assert lay.radar.w == pytest.approx(lay.radar.h)
    assert len(lay.mode_buttons) == 3
    assert len(lay.level_buttons) == 2

    # UV <-> screen roundtrip (top-left UV (0,0) = radar.x, radar.top)
    px, py = mapradar.uv_to_screen(lay.radar, 0.0, 0.0)
    assert (px, py) == pytest.approx((lay.radar.x, lay.radar.top))
    assert mapradar.screen_to_uv(lay.radar, px, py) == pytest.approx((0.0, 0.0))

    px2, py2 = mapradar.uv_to_screen(lay.radar, 0.75, 0.25)
    assert mapradar.screen_to_uv(lay.radar, px2, py2) == pytest.approx((0.75, 0.25))

    # Hit testing
    assert mapradar.hit_test(lay, 5.0, 5.0) == ("outside", "")
    assert mapradar.hit_test(lay, lay.close.x + 5.0, lay.close.y + 5.0) == ("close", "")
    assert mapradar.hit_test(lay, lay.reset_crop_btn.x + 5.0, lay.reset_crop_btn.y + 5.0) == ("reset_crop", "")
    assert mapradar.hit_test(lay, lay.radar.x + 20.0, lay.radar.y + 20.0) == ("radar", "")
    for mode_key, rect in lay.mode_buttons:
        assert mapradar.hit_test(lay, rect.x + 5.0, rect.y + 5.0) == ("mode", mode_key)
    for level_key, rect in lay.level_buttons:
        assert mapradar.hit_test(lay, rect.x + 5.0, rect.y + 5.0) == ("level", level_key)


def test_pins_from_spots_and_nearest_pin():
    @dataclass
    class _Spot:
        key: str
        label: str
        kind: str
        origin: tuple[float, float, float]

    d2 = mapradar.parse_overview("de_dust2", DUST2_OVERVIEW)
    assert d2 is not None
    spots = [
        _Spot("ct_spawn", "CT Spawn", "spawn", (222.9, 2286.3, 0.0)),
        _Spot("t_spawn", "T Spawn", "spawn", (-760.7, -836.2, 0.0)),
        _Spot("bombsite_a", "Bombsite A", "bombsite", (792.3, 2746.3, 0.0)),
        _Spot("camera_1", "Cam 1", "camera", (0.0, 0.0, 100.0)),
    ]
    pins = mapradar.pins_from_spots(d2, spots)
    assert len(pins) == 3  # cameras filtered out
    assert [p.kind for p in pins] == ["ct_spawn", "t_spawn", "bombsite"]
    ct = pins[0]
    found = mapradar.nearest_pin(pins, ct.u + 0.005, ct.v - 0.005)
    assert found == ct


def test_nuke_multi_level_pins_filter_upper_and_lower_independently():
    @dataclass
    class _Spot:
        key: str
        label: str
        kind: str
        origin: tuple[float, float, float]

    nuke = mapradar.parse_overview(
        "de_nuke",
        NUKE_OVERVIEW,
        radar_vtex="panorama/images/overheadmaps/de_nuke_radar_psd.vtex_c",
        lower_radar_vtex="panorama/images/overheadmaps/de_nuke_lower_radar_psd.vtex_c",
    )
    assert nuke is not None
    spots = [
        _Spot("site_a", "Bombsite A", "bombsite", (650.0, -950.0, -350.0)),
        _Spot("site_b", "Bombsite B", "bombsite", (650.0, -950.0, -760.0)),
    ]
    pins = mapradar.pins_from_spots(nuke, spots)
    assert len(pins) == 2
    upper = mapradar.nearest_pin(pins, pins[0].u, pins[0].v, level=mapradar.LEVEL_UPPER)
    lower = mapradar.nearest_pin(pins, pins[0].u, pins[0].v, level=mapradar.LEVEL_LOWER)
    assert upper is not None and upper.key == "site_a" and upper.level == mapradar.LEVEL_UPPER
    assert lower is not None and lower.key == "site_b" and lower.level == mapradar.LEVEL_LOWER
    assert lower.blender_z == pytest.approx(-760.0 * mapradar.UNIT)
