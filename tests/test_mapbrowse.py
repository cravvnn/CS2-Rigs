"""Pure-Python unit tests for cs2_rigs.core.mapbrowse (0 bpy/bmesh/mathutils/numpy imports)."""

from __future__ import annotations

import ast
from pathlib import Path

from core import catalog as cat_mod
from core import mapbrowse as mb


def test_core_mapbrowse_has_zero_blender_or_numpy_imports():
    src = Path(mb.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                for forbidden in ("bpy", "bmesh", "mathutils", "numpy"):
                    assert not alias.name.startswith(forbidden), f"Forbidden {forbidden} import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for forbidden in ("bpy", "bmesh", "mathutils", "numpy"):
                assert not mod.startswith(forbidden), f"Forbidden {forbidden} import: {mod}"


def test_classify_map_covers_all_five_categories():
    for active in (
        "de_ancient",
        "de_anubis",
        "de_dust2",
        "de_inferno",
        "de_mirage",
        "de_nuke",
        "de_overpass",
        "de_train",
        "de_vertigo",
    ):
        assert mb.classify_map(active) == mb.CAT_ACTIVE_DUTY

    for dh in ("cs_italy", "cs_office", "de_cache", "de_cbble", "de_ancient_night", "de_eldorado"):
        assert mb.classify_map(dh) == mb.CAT_DEFUSAL_HOSTAGE

    for ar in ("ar_baggage", "ar_pool_day", "ar_shoots", "ar_shoots_night", "rush_001", "dz_blacksite"):
        assert mb.classify_map(ar) == mb.CAT_ARMS_RACE

    for van in ("de_inferno_vanity", "warehouse_vanity", "workshop_preview_dust2", "workshop_preview_ancient"):
        assert mb.classify_map(van) == mb.CAT_VANITY

    assert mb.classify_map("de_dust2_guide_v2", source="workshop") == mb.CAT_WORKSHOP
    assert mb.classify_map("aim_blank", source="workshop") == mb.CAT_WORKSHOP


def test_clean_map_label():
    assert mb.clean_map_label("de_dust2") == "Dust II"
    assert mb.clean_map_label("de_mirage") == "Mirage"
    assert mb.clean_map_label("de_ancient_night") == "Ancient (Night)"
    assert mb.clean_map_label("cs_office") == "Office"
    assert mb.clean_map_label("ar_pool_day") == "Pool Day"
    assert mb.clean_map_label("de_inferno_vanity") == "Inferno (Vanity Backdrop)"
    assert mb.clean_map_label("warehouse_vanity") == "Warehouse (Vanity Backdrop)"
    assert mb.clean_map_label("workshop_preview_dust2") == "Dust II (Workshop Preview)"
    assert mb.clean_map_label("de_lake", source="workshop") == "Lake"


def test_resolve_map_screenshots_1080p_360p_radar_and_vanity_fallback():
    paths = [
        "panorama/images/map_icons/screenshots/1080p/de_mirage_3_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/de_mirage_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/de_mirage_1_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/de_mirage_2_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/de_dust2_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/de_dust2_1_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/rush_001_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/rush_001_1_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/rush_001_2_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/random_png.vtex_c",
        "panorama/images/map_icons/screenshots/360p/de_legacy_png.vtex_c",
        "panorama/images/overheadmaps/de_radaronly_radar_psd.vtex_c",
        "panorama/images/overheadmaps/de_radaronly_lower_radar_psd.vtex_c",
        "panorama/images/overheadmaps/de_mirage_radar_psd.vtex_c",
    ]
    idx = mb.resolve_map_screenshots(paths)

    # Hero shot is always first, followed by numbered angles in order.
    assert idx.screenshots_for("de_mirage") == (
        "panorama/images/map_icons/screenshots/1080p/de_mirage_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/de_mirage_1_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/de_mirage_2_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/de_mirage_3_png.vtex_c",
    )
    # Numbered base name (`rush_001`) stays intact while its `_1`, `_2` angles attach cleanly.
    assert idx.screenshots_for("rush_001") == (
        "panorama/images/map_icons/screenshots/1080p/rush_001_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/rush_001_1_png.vtex_c",
        "panorama/images/map_icons/screenshots/1080p/rush_001_2_png.vtex_c",
    )
    # 360p and radar fallbacks work when 1080p is absent.
    assert idx.screenshots_for("de_legacy") == (
        "panorama/images/map_icons/screenshots/360p/de_legacy_png.vtex_c",
    )
    assert idx.screenshots_for("de_radaronly") == (
        "panorama/images/overheadmaps/de_radaronly_radar_psd.vtex_c",
    )
    # Vanity and workshop_preview backdrops inherit their base map's 1080p shots.
    assert idx.screenshots_for("de_mirage_vanity") == idx.screenshots_for("de_mirage")
    assert idx.screenshots_for("workshop_preview_dust2") == idx.screenshots_for("de_dust2")
    # Unbundled workshop maps return empty tuple.
    assert idx.screenshots_for("aim_blank") == ()


def test_build_filter_and_count_maps():
    shot_idx = mb.resolve_map_screenshots(
        [
            "panorama/images/map_icons/screenshots/1080p/de_mirage_png.vtex_c",
            "panorama/images/map_icons/screenshots/1080p/de_mirage_1_png.vtex_c",
            "panorama/images/map_icons/screenshots/1080p/cs_office_png.vtex_c",
            "panorama/images/map_icons/screenshots/1080p/ar_baggage_png.vtex_c",
        ]
    )
    game_maps = [
        cat_mod.GameMap("de_mirage", "maps/de_mirage.vpk", "official"),
        cat_mod.GameMap("cs_office", "maps/cs_office.vpk", "official"),
        cat_mod.GameMap("ar_baggage", "maps/ar_baggage.vpk", "official"),
        cat_mod.GameMap("de_mirage_vanity", "maps/de_mirage_vanity.vpk", "official"),
        cat_mod.GameMap("aim_blank", "workshop/123/aim_blank.vpk", "workshop"),
    ]
    items = mb.build_map_items(
        game_maps,
        shot_idx,
        built_check=lambda gm: gm.name == "de_mirage",
        lightmaps_check=lambda gm: gm.name == "de_mirage",
    )
    assert len(items) == 5
    # Active Duty comes first.
    assert items[0].name == "de_mirage"
    assert items[0].built is True and items[0].lightmaps_ready is True
    assert len(items[0].screenshots) == 2

    cats = mb.build_categories(items)
    cnts = mb.category_counts(items, cats)
    assert cnts[mb.ALL_CATEGORY] == 5
    assert cnts[mb.CAT_ACTIVE_DUTY] == 1
    assert cnts[mb.CAT_DEFUSAL_HOSTAGE] == 1
    assert cnts[mb.CAT_ARMS_RACE] == 1
    assert cnts[mb.CAT_VANITY] == 1
    assert cnts[mb.CAT_WORKSHOP] == 1

    assert [m.name for m in mb.filter_maps(items, query="mirage")] == ["de_mirage", "de_mirage_vanity"]
    assert [m.name for m in mb.filter_maps(items, category=mb.CAT_VANITY, query="mirage")] == ["de_mirage_vanity"]
    assert [m.name for m in mb.filter_maps(items, query="built")] == ["de_mirage"]


def test_map_layout_and_hit_testing():
    for scale in (1.0, 1.25):
        lay = mb.compute_layout(1440, 860, scale=scale)
        assert lay.stage.w > 180 and lay.stage.h > 100
        # Zero overlap between inspector controls.
        assert lay.prev_angle_btn.right < lay.next_angle_btn.x
        assert lay.link_toggle.right < lay.sky_toggle.x
        assert lay.env_btn.right < lay.add_btn.x
        assert lay.add_btn.right <= lay.inspector.right

    lay = mb.compute_layout(1440, 860, scale=1.0)
    assert mb.hit_test(lay, 2, 2) == ("outside", -1)
    assert mb.hit_test(lay, lay.close.x + 5, lay.close.y + 5) == ("close", -1)
    assert mb.hit_test(lay, lay.search.x + 8, lay.search.y + 8) == ("search", -1)
    assert mb.hit_test(lay, lay.rail.x + 12, lay.rail.top - 8, rail_rows=6) == ("rail", 0)

    c0 = mb.grid_card_rect(lay, 0, 0.0)
    assert mb.hit_test(lay, c0.x + 10, c0.y + 10, rail_rows=6, item_count=20) == ("card", 0)

    assert mb.hit_test(lay, lay.prev_angle_btn.x + 5, lay.prev_angle_btn.y + 5, has_multi_angles=True) == ("prev_angle", -1)
    assert mb.hit_test(lay, lay.next_angle_btn.x + 5, lay.next_angle_btn.y + 5, has_multi_angles=True) == ("next_angle", -1)
    assert mb.hit_test(lay, lay.prev_angle_btn.x + 5, lay.prev_angle_btn.y + 5, has_multi_angles=False) == ("inspector", -1)

    assert mb.hit_test(lay, lay.link_toggle.x + 5, lay.link_toggle.y + 5) == ("link_toggle", -1)
    assert mb.hit_test(lay, lay.sky_toggle.x + 5, lay.sky_toggle.y + 5) == ("sky_toggle", -1)
    assert mb.hit_test(lay, lay.env_btn.x + 5, lay.env_btn.y + 5) == ("env_btn", -1)
    assert mb.hit_test(lay, lay.add_btn.x + 5, lay.add_btn.y + 5) == ("add_btn", -1)
    assert mb.hit_test(lay, lay.add_btn.x + 5, lay.add_btn.y + 5, has_selection=False) == ("inspector", -1)

    total_h = mb.grid_total_height(lay, 51)
    assert total_h > lay.grid.h
    bar = mb.thumb(lay.grid, total_h, 0.0, lay.scale)
    assert bar is not None
    assert mb.hit_test(lay, lay.grid.right - 3, lay.grid.top - 10, item_count=51) == ("grid_bar", -1)
    scrolled = mb.scroll_to_show_card(lay, 0.0, 40)
    assert scrolled > 0.0
    restored = mb.scroll_for_thumb(lay.grid, total_h, lay.scale, lay.grid.top - 40.0)
    assert 0.0 < restored <= mb.max_scroll(total_h, lay.grid.h)
