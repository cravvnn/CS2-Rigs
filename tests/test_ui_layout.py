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


def test_init_wm_property_register_unregister_symmetry_and_wavec_ops():
    init_path = Path(ui_layout.__file__).resolve().parents[1] / "__init__.py"
    tree = ast.parse(init_path.read_text(encoding="utf-8"))

    reg_props: set[str] = set()
    unreg_props: set[str] = set()
    classes_tuple: set[str] = set()

    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "_classes" and isinstance(node.value, ast.Tuple):
                    for elt in node.value.elts:
                        if isinstance(elt, ast.Name):
                            classes_tuple.add(elt.id)
        elif isinstance(node, ast.FunctionDef) and node.name == "register":
            for sub in ast.walk(node):
                if isinstance(sub, ast.Assign):
                    for target in sub.targets:
                        if (
                            isinstance(target, ast.Attribute)
                            and isinstance(target.value, ast.Name)
                            and target.value.id == "wm"
                            and target.attr.startswith("cs2rig_")
                        ):
                            reg_props.add(target.attr)
        elif isinstance(node, ast.FunctionDef) and node.name == "unregister":
            for sub in ast.walk(node):
                if isinstance(sub, ast.For) and isinstance(sub.iter, ast.Tuple):
                    vals = [
                        elt.value
                        for elt in sub.iter.elts
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str) and elt.value.startswith("cs2rig_")
                    ]
                    if vals:
                        unreg_props.update(vals)

    assert reg_props, "Failed to parse registered cs2rig_* WM properties"
    assert reg_props == unreg_props, (
        f"WM property asymmetry! missing from unregister={sorted(reg_props - unreg_props)}, "
        f"extra in unregister={sorted(unreg_props - reg_props)}"
    )
    assert {
        "cs2rig_eye_yaw",
        "cs2rig_eye_pitch",
        "cs2rig_eye_override",
        "cs2rig_nla_mask",
        "cs2rig_nla_layer_influence",
        "cs2rig_vfx_fire_mode",
        "cs2rig_vfx_recoil_kick",
        "cs2rig_vfx_burst_count",
    } <= reg_props
    assert {
        "CS2RIG_OT_eye_look_at_camera",
        "CS2RIG_OT_eye_reset",
        "CS2RIG_OT_layer_clip_nla",
        "CS2RIG_OT_clear_nla_layers",
        "CS2RIG_OT_fire_rpm_burst",
        "CS2RIG_OT_defuse_pose",
    } <= classes_tuple
