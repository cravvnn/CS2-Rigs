"""Tests for the pure-Python Look & HDRI Browser data model, filtering, layout, and hit testing."""

import pytest

from core import hdri, studio, studiobrowse


def _sample_hdris() -> list[hdri.Skybox]:
    return [
        hdri.Skybox(key="inspect_agents", label="CS2 Agent Inspect", category="inspect", source_kind="texture", texture="materials/fx/inspect_agents_custom_cubemap.vtex_c"),
        hdri.Skybox(key="dust2", label="Dust II", material="materials/skybox/sky_de_dust2.vmat", map="de_dust2", category="competitive"),
        hdri.Skybox(key="cobblestone", label="Cobblestone", material="materials/skybox/sky_cbble_sunset.vmat", map="de_cbble", category="sunset"),
        hdri.Skybox(key="train", label="Train", material="materials/skybox/sky_overcast_01.vmat", map="de_train", category="overcast"),
        hdri.Skybox(key="rain_night", label="Rain Night", material="materials/skybox/sky_rain_night_01.vmat", category="night"),
        hdri.Skybox(key="cbble_armory", label="Cobblestone Armory", category="interior", source_kind="texture", texture="materials/cubemaps/cbble_warm_interior_3_exr_2faffb82.vtex_c"),
        hdri.Skybox(key="custom_loft", label="Loft Studio", category="custom", source_kind="file", file_path="/tmp/loft_studio.exr"),
    ]


def _sample_user_presets() -> list[studio.StudioPreset]:
    return [
        studio.StudioPreset(name="My Weapon Shot", lighting_preset="showcase", backdrop_mode="reflective", hdri_key="nuke_softbox"),
        studio.StudioPreset(name="Dark Portrait", lighting_preset="noir", framing="portrait"),
    ]


def test_build_items_and_tree_structure():
    presets = [studio.get_preset(k) for k in studio.PRESET_ORDER]
    items = studiobrowse.build_items(presets, _sample_user_presets(), _sample_hdris())
    assert len(items) == 9 + 2 + 7
    assert sum(1 for item in items if item.kind == "studio") == 9
    assert sum(1 for item in items if item.kind == "user_preset") == 2
    assert sum(1 for item in items if item.kind == "hdri") == 7

    tree = studiobrowse.build_tree(items)
    keys = [node.key for node in tree]
    assert keys == [
        "all",
        "studio",
        "user_preset",
        "hdri_inspect",
        "hdri_skies",
        "competitive",
        "sunset",
        "overcast",
        "night",
        "hdri_interior",
        "hdri_custom",
    ]
    assert all(not node.dimmed for node in tree)

    # Without user presets or custom HDRIs, those nodes are dimmed.
    items_empty = studiobrowse.build_items(presets, [], [s for s in _sample_hdris() if s.category != "custom"])
    tree_empty = {node.key: node for node in studiobrowse.build_tree(items_empty)}
    assert tree_empty["user_preset"].dimmed is True
    assert tree_empty["hdri_custom"].dimmed is True


def test_filter_items_and_counts():
    presets = [studio.get_preset(k) for k in studio.PRESET_ORDER]
    items = studiobrowse.build_items(presets, _sample_user_presets(), _sample_hdris())
    tree = studiobrowse.build_tree(items)
    by_key = {node.key: node for node in tree}

    all_counts = studiobrowse.counts(items, tree, "")
    assert all_counts["all"] == len(items)
    assert all_counts["studio"] == 9
    assert all_counts["user_preset"] == 2
    assert all_counts["hdri_inspect"] == 1
    assert all_counts["hdri_skies"] == 4
    assert all_counts["competitive"] == 1
    assert all_counts["sunset"] == 1
    assert all_counts["overcast"] == 1
    assert all_counts["night"] == 1
    assert all_counts["hdri_interior"] == 1
    assert all_counts["hdri_custom"] == 1

    # Search filters both list and counts consistently.
    filtered = studiobrowse.filter_items(items, by_key["all"], "cobblestone")
    assert {item.key for item in filtered} == {"cobblestone", "cbble_armory"}
    q_counts = studiobrowse.counts(items, tree, "cobblestone")
    assert q_counts["all"] == 2
    assert q_counts["hdri_skies"] == 1
    assert q_counts["sunset"] == 1
    assert q_counts["hdri_interior"] == 1
    assert q_counts["studio"] == 0


@pytest.mark.parametrize(
    ("width", "height", "scale", "covered"),
    [
        (1920, 1080, 1.0, (0, 0, 0, 0)),
        (2560, 1440, 2.0, (60, 30, 280, 50)),
        (800, 500, 1.0, (40, 20, 220, 30)),
        (1400, 900, 1.5, (50, 25, 240, 40)),
    ],
)
def test_layout_geometry_is_well_formed_and_non_overlapping(width, height, scale, covered):
    lay = studiobrowse.layout(width, height, scale, covered)
    assert lay.panel.w > 0 and lay.panel.h > 0
    assert lay.panel.x >= 0 and lay.panel.y >= 0
    assert lay.panel.right <= width + 1e-6 and lay.panel.top <= height + 1e-6

    # Stage, caption, and buttons stay inside preview without overlapping.
    for rect in (lay.stage, lay.caption, lay.apply_btn, lay.apply_close_btn):
        assert rect.x >= lay.preview.x - 1e-6
        assert rect.right <= lay.preview.right + 1e-6
        assert rect.y >= lay.preview.y - 1e-6
        assert rect.top <= lay.preview.top + 1e-6

    assert lay.apply_btn.right <= lay.apply_close_btn.x + 1e-6
    assert lay.apply_btn.top <= lay.caption.y + 1e-6
    assert lay.caption.top <= lay.stage.y + 1e-6


def test_hit_testing_covers_all_regions_and_scrollbars():
    lay = studiobrowse.layout(1600, 900, 1.0)
    tree_rows = 40
    list_rows = 60

    assert studiobrowse.hit(lay, lay.panel.x - 5, lay.panel.y - 5, tree_rows, 0.0, list_rows, 0.0) == ("outside", -1)
    assert studiobrowse.hit(lay, lay.close.x + 4, lay.close.y + 4, tree_rows, 0.0, list_rows, 0.0) == ("close", -1)
    assert studiobrowse.hit(lay, lay.search.x + 8, lay.search.y + 8, tree_rows, 0.0, list_rows, 0.0) == ("search", -1)
    assert studiobrowse.hit(lay, lay.tree.x + 8, lay.tree.top - 5, tree_rows, 0.0, list_rows, 0.0) == ("tree", 0)
    assert studiobrowse.hit(lay, lay.list.x + 8, lay.list.top - lay.row - 5, tree_rows, 0.0, list_rows, 0.0) == ("list", 1)

    # Scrollbars on right edge of tree and list columns.
    assert studiobrowse.hit(lay, lay.tree.right - 2, lay.tree.y + 20, tree_rows, 0.0, list_rows, 0.0) == ("tree_bar", -1)
    assert studiobrowse.hit(lay, lay.list.right - 2, lay.list.y + 20, tree_rows, 0.0, list_rows, 0.0) == ("list_bar", -1)

    # Preview buttons when selection is active vs absent.
    assert studiobrowse.hit(lay, lay.apply_btn.x + 5, lay.apply_btn.y + 5, tree_rows, 0.0, list_rows, 0.0, has_selection=True) == ("apply", -1)
    assert studiobrowse.hit(lay, lay.apply_close_btn.x + 5, lay.apply_close_btn.y + 5, tree_rows, 0.0, list_rows, 0.0, has_selection=True) == ("apply_close", -1)
    assert studiobrowse.hit(lay, lay.apply_btn.x + 5, lay.apply_btn.y + 5, tree_rows, 0.0, list_rows, 0.0, has_selection=False) == ("preview", -1)
    assert studiobrowse.hit(lay, lay.stage.x + 10, lay.stage.y + 10, tree_rows, 0.0, list_rows, 0.0) == ("preview", -1)


def test_scroll_helpers_roundtrip():
    lay = studiobrowse.layout(1600, 900, 1.0)
    assert studiobrowse.thumb(lay.list, lay.row, 0.0, 2, lay.scale) is None
    bar = studiobrowse.thumb(lay.list, lay.row, 0.0, 80, lay.scale)
    assert bar is not None
    assert studiobrowse.scroll_for_thumb(lay.list, lay.row, 80, lay.scale, bar.top) == pytest.approx(0.0)
    shown = studiobrowse.scroll_to_show(0.0, 40, lay.row, lay.list)
    assert shown > 0.0
    assert studiobrowse.clamp_scroll(shown, 80, lay.row, lay.list) == pytest.approx(shown)
