"""Tests for the pure-Python Combat FX Browser data model, filtering, layout, and hit testing."""

from __future__ import annotations

import pytest

from core import combat_vfx as vfx
from core import vfxbrowse


def _sample_profiles() -> dict[str, vfx.WeaponVfxProfile]:
    keys = ("ak47", "m4a1_silencer", "glock18", "elite", "p90", "mp5sd", "awp", "nova", "m249", "taser")
    return {k: vfx.fallback_profile(k) for k in keys}


def test_build_items_and_tree_structure():
    presets = [vfx.get_preset(k) for k in vfx.PRESET_ORDER]
    profiles = _sample_profiles()
    items = vfxbrowse.build_items(presets, profiles)

    assert len(items) == len(vfx.PRESET_ORDER) + len(profiles)
    assert sum(1 for item in items if item.kind == "preset") == 8
    assert sum(1 for item in items if item.kind == "weapon") == len(profiles)

    tree = vfxbrowse.build_tree(items)
    keys = [node.key for node in tree]
    assert keys == [
        "all",
        "preset",
        "weapon",
        "rifle",
        "pistol",
        "smg",
        "sniper",
        "shotgun",
        "lmg",
        "taser",
    ]
    assert all(not node.dimmed for node in tree)

    # Without weapons, weapon nodes are dimmed cleanly.
    items_only_presets = vfxbrowse.build_items(presets, {})
    tree_empty = {node.key: node for node in vfxbrowse.build_tree(items_only_presets)}
    assert tree_empty["preset"].dimmed is False
    assert tree_empty["weapon"].dimmed is True
    assert tree_empty["rifle"].dimmed is True


def test_filter_items_and_counts():
    presets = [vfx.get_preset(k) for k in vfx.PRESET_ORDER]
    profiles = _sample_profiles()
    items = vfxbrowse.build_items(presets, profiles)
    tree = vfxbrowse.build_tree(items)
    by_key = {node.key: node for node in tree}

    all_counts = vfxbrowse.counts(items, tree, "")
    assert all_counts["all"] == len(items)
    assert all_counts["preset"] == 8
    assert all_counts["weapon"] == 10
    assert all_counts["rifle"] == 2
    assert all_counts["pistol"] == 2
    assert all_counts["smg"] == 2
    assert all_counts["sniper"] == 1
    assert all_counts["shotgun"] == 1
    assert all_counts["lmg"] == 1
    assert all_counts["taser"] == 1

    # Search filters list and counts consistently.
    filtered = vfxbrowse.filter_items(items, by_key["all"], "silenc")
    assert "mp5sd" in {item.key for item in filtered}
    q_counts = vfxbrowse.counts(items, tree, "awp")
    assert q_counts["all"] == 1
    assert q_counts["weapon"] == 1
    assert q_counts["sniper"] == 1
    assert q_counts["preset"] == 0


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
    lay = vfxbrowse.compute_layout(width, height, scale, covered)
    assert lay == vfxbrowse.layout(width, height, scale, covered)
    assert lay.panel.w > 0 and lay.panel.h > 0
    assert lay.panel.x >= 0 and lay.panel.y >= 0
    assert lay.panel.right <= width + 1e-6 and lay.panel.top <= height + 1e-6

    for rect in (lay.stage, lay.caption, lay.apply_btn, lay.apply_close_btn):
        assert rect.x >= lay.preview.x - 1e-6
        assert rect.right <= lay.preview.right + 1e-6
        assert rect.y >= lay.preview.y - 1e-6
        assert rect.top <= lay.preview.top + 1e-6

    assert lay.apply_btn.right <= lay.apply_close_btn.x + 1e-6
    assert lay.apply_btn.top <= lay.caption.y + 1e-6
    assert lay.caption.top <= lay.stage.y + 1e-6


def test_hit_testing_covers_all_regions_and_scrollbars():
    lay = vfxbrowse.compute_layout(1600, 900, 1.0)
    tree_rows = 40
    list_rows = 60

    assert vfxbrowse.hit_test(lay, lay.panel.x - 5, lay.panel.y - 5, tree_rows, 0.0, list_rows, 0.0) == ("outside", -1)
    assert vfxbrowse.hit_test(lay, lay.close.x + 4, lay.close.y + 4, tree_rows, 0.0, list_rows, 0.0) == ("close", -1)
    assert vfxbrowse.hit_test(lay, lay.search.x + 8, lay.search.y + 8, tree_rows, 0.0, list_rows, 0.0) == ("search", -1)
    assert vfxbrowse.hit_test(lay, lay.tree.x + 8, lay.tree.top - 5, tree_rows, 0.0, list_rows, 0.0) == ("tree", 0)
    assert vfxbrowse.hit_test(lay, lay.list.x + 8, lay.list.top - lay.row - 5, tree_rows, 0.0, list_rows, 0.0) == ("list", 1)

    assert vfxbrowse.hit_test(lay, lay.tree.right - 2, lay.tree.y + 20, tree_rows, 0.0, list_rows, 0.0) == ("tree_bar", -1)
    assert vfxbrowse.hit_test(lay, lay.list.right - 2, lay.list.y + 20, tree_rows, 0.0, list_rows, 0.0) == ("list_bar", -1)

    assert vfxbrowse.hit_test(lay, lay.apply_btn.x + 5, lay.apply_btn.y + 5, tree_rows, 0.0, list_rows, 0.0, has_selection=True) == ("apply", -1)
    assert vfxbrowse.hit_test(lay, lay.apply_close_btn.x + 5, lay.apply_close_btn.y + 5, tree_rows, 0.0, list_rows, 0.0, has_selection=True) == ("apply_close", -1)
    assert vfxbrowse.hit_test(lay, lay.apply_btn.x + 5, lay.apply_btn.y + 5, tree_rows, 0.0, list_rows, 0.0, has_selection=False) == ("preview", -1)
    assert vfxbrowse.hit_test(lay, lay.stage.x + 10, lay.stage.y + 10, tree_rows, 0.0, list_rows, 0.0) == ("preview", -1)


def test_scroll_helpers_roundtrip():
    lay = vfxbrowse.compute_layout(1600, 900, 1.0)
    assert vfxbrowse.thumb(lay.list, lay.row, 0.0, 2, lay.scale) is None
    bar = vfxbrowse.thumb(lay.list, lay.row, 0.0, 80, lay.scale)
    assert bar is not None
    assert vfxbrowse.scroll_for_thumb(lay.list, lay.row, 80, lay.scale, bar.top) == pytest.approx(0.0)
    shown = vfxbrowse.scroll_to_show(0.0, 40, lay.row, lay.list)
    assert shown > 0.0
    assert vfxbrowse.clamp_scroll(shown, 80, lay.row, lay.list) == pytest.approx(shown)
