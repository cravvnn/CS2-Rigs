"""Unit tests for pure-Python workspace layout and context-routing rules."""

from __future__ import annotations

import ast
from pathlib import Path

from core import ui_layout


def test_ui_layout_has_no_blender_or_numeric_imports():
    src = Path(ui_layout.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = {"bpy", "mathutils", "numpy", "bmesh", "blf", "gpu"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden), f"Forbidden imports found: {imported & forbidden}"


def test_tab_items_match_tab_order_and_are_blender_5tuples():
    assert [item[0] for item in ui_layout.TAB_ITEMS] == list(ui_layout.TAB_ORDER)
    for idx, item in enumerate(ui_layout.TAB_ITEMS):
        assert len(item) == 5
        tab_id, label, desc, icon, number = item
        assert tab_id in ui_layout.TAB_SECTIONS
        assert label and len(label) <= 10
        assert desc
        assert icon
        assert number == idx


def test_every_classic_section_is_covered_across_tabs_plus_tools():
    tab_union: set[str] = set()
    for tab in ui_layout.TAB_ORDER:
        tab_union.update(ui_layout.TAB_SECTIONS[tab])
    classic = set(ui_layout.CLASSIC_SECTIONS)
    assert classic - {"tools"} <= tab_union
    assert "tools" in classic
    assert "tools" not in tab_union


def test_visible_sections_per_tab_and_toggles():
    for tab in ui_layout.TAB_ORDER:
        base = ui_layout.visible_sections(tab)
        assert base == ui_layout.TAB_SECTIONS[tab]
        assert "tools" not in base
        with_tools = ui_layout.visible_sections(tab, show_tools=True)
        assert with_tools == (*base, "tools")
        all_secs = ui_layout.visible_sections(tab, show_all=True)
        assert all_secs == ui_layout.CLASSIC_SECTIONS
        assert "tools" in all_secs
        assert len(base) < len(all_secs)


def test_visible_sections_unknown_tab_falls_back_to_character():
    assert ui_layout.visible_sections("UNKNOWN") == ui_layout.TAB_SECTIONS[ui_layout.TAB_CHARACTER]


def test_context_jump_target_show_all_and_none_never_nag():
    for tab in ui_layout.TAB_ORDER:
        for kind in (
            "agent",
            "fp_arms",
            "weapon",
            "holstered",
            "utility_fx",
            "weather",
            "world_prop",
            "prop",
            "map_lamp",
            "none",
        ):
            assert ui_layout.context_jump_target(tab, show_all=True, selection_kind=kind) is None
        assert ui_layout.context_jump_target(tab, show_all=False, selection_kind="none") is None
        assert ui_layout.context_jump_target(tab, show_all=False, selection_kind="") is None


def test_context_jump_target_fx_selections():
    for kind in ("utility_fx", "weather"):
        assert ui_layout.context_jump_target(ui_layout.TAB_FX, show_all=False, selection_kind=kind) is None
        for other in (ui_layout.TAB_CHARACTER, ui_layout.TAB_ANIMATE, ui_layout.TAB_WORLD):
            assert ui_layout.context_jump_target(other, show_all=False, selection_kind=kind) == (
                ui_layout.TAB_FX,
                "Open FX",
                "FX & Studio",
            )


def test_context_jump_target_world_selections():
    for kind in ("world_prop", "prop", "map_lamp"):
        assert ui_layout.context_jump_target(ui_layout.TAB_WORLD, show_all=False, selection_kind=kind) is None
        for other in (ui_layout.TAB_CHARACTER, ui_layout.TAB_ANIMATE, ui_layout.TAB_FX):
            assert ui_layout.context_jump_target(other, show_all=False, selection_kind=kind) == (
                ui_layout.TAB_WORLD,
                "Open World",
                "World",
            )


def test_context_jump_target_character_selections_only_prompt_from_world():
    for kind in ("agent", "fp_arms", "weapon", "holstered"):
        assert ui_layout.context_jump_target(ui_layout.TAB_WORLD, show_all=False, selection_kind=kind) == (
            ui_layout.TAB_CHARACTER,
            "Open Character",
            "Character",
        )
        for non_nagging in (ui_layout.TAB_CHARACTER, ui_layout.TAB_ANIMATE, ui_layout.TAB_FX):
            assert ui_layout.context_jump_target(non_nagging, show_all=False, selection_kind=kind) is None
