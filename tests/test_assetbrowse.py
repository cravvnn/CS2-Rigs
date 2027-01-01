"""Unit tests for cs2_rigs.core.assetbrowse (100% pure Python, zero Blender/NumPy)."""

from __future__ import annotations

import ast
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import assetbrowse as ab

FORBIDDEN_IMPORTS = {"bpy", "bmesh", "mathutils", "numpy"}


def _imported_top_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module.split(".", 1)[0])
    return found


def test_core_modules_have_zero_blender_or_numpy_imports():
    repo_root = Path(__file__).resolve().parents[1]
    for rel in ("cs2_rigs/core/assetbrowse.py", "cs2_rigs/core/loadouts.py"):
        imports = _imported_top_modules(repo_root / rel)
        assert not (imports & FORBIDDEN_IMPORTS), f"{rel} imported forbidden modules: {imports & FORBIDDEN_IMPORTS}"


SAMPLE_VPK_PATHS = [
    # Agents (portrait + square + faction fallback)
    "panorama/images/econ/characters/customplayer_ctm_diver_varianta_png.vtex_c",
    "panorama/images/econ/characters/customplayer_ctm_diver_varianta_square_png.vtex_c",
    "panorama/images/econ/characters/customplayer_ctm_sas_png.vtex_c",
    "panorama/images/econ/characters/customplayer_tm_leet_varianta_png.vtex_c",
    "panorama/images/econ/characters/customplayer_ct_map_based_png.vtex_c",
    "panorama/images/econ/characters/customplayer_t_map_based_png.vtex_c",
    # Base weapons + aliases
    "panorama/images/econ/weapons/base_weapons/weapon_ak47_png.vtex_c",
    "panorama/images/econ/weapons/base_weapons/weapon_m4a1_png.vtex_c",
    "panorama/images/econ/weapons/base_weapons/weapon_glock_png.vtex_c",
    "panorama/images/econ/weapons/base_weapons/weapon_incgrenade_png.vtex_c",
    "panorama/images/econ/weapons/base_weapons/weapon_bayonet_png.vtex_c",
    "panorama/images/econ/weapons/base_weapons/weapon_knife_m9_bayonet_png.vtex_c",
    "panorama/images/econ/weapons/base_weapons/weapon_knife_survival_bowie_png.vtex_c",
    "panorama/images/econ/weapons/base_weapons/weapon_knife_gypsy_jackknife_png.vtex_c",
    "panorama/images/econ/weapons/base_weapons/weapon_knife_widowmaker_png.vtex_c",
    "panorama/images/econ/weapons/base_weapons/weapon_knife_png.vtex_c",
    "panorama/images/econ/weapons/base_weapons/weapon_knife_t_png.vtex_c",
    "panorama/images/econ/weapons/base_weapons/weapon_c4_png.vtex_c",
    # Weapon skins (_light preferred over _medium/_heavy)
    "panorama/images/econ/default_generated/weapon_ak47_cu_ak47_cobra_heavy_png.vtex_c",
    "panorama/images/econ/default_generated/weapon_ak47_cu_ak47_cobra_light_png.vtex_c",
    "panorama/images/econ/default_generated/weapon_m4a1_cu_m4a4_howling_light_png.vtex_c",
    "panorama/images/econ/default_generated/weapon_knife_m9_bayonet_am_marble_fade_medium_png.vtex_c",
    # Gloves
    "panorama/images/econ/default_generated/sporty_gloves_sporty_purple_light_png.vtex_c",
    "panorama/images/econ/default_generated/motorcycle_gloves_motorcycle_basic_black_light_png.vtex_c",
    # Stickers (clean + slab duplicate)
    "panorama/images/econ/stickers/stickers2/crown_foil_png.vtex_c",
    "panorama/images/econ/stickers/stickers2/crown_foil_1355_37_png.vtex_c",
    "panorama/images/econ/stickers/katowice2014/ibuypower_holo_png.vtex_c",
    # Charms
    "panorama/images/econ/keychains/drboom/kc_db_8ball_png.vtex_c",
    "panorama/images/econ/keychains/cologne2026/kc_cologne2026_png.vtex_c",
    # Unrelated path (should be ignored)
    "models/props/crate.vmdl_c",
]


def test_resolve_econ_icons_matches_all_categories():
    idx = ab.resolve_econ_icons(SAMPLE_VPK_PATHS)

    # Agents: prefers non-square portrait, falls back to faction when variant missing.
    assert idx.agent_icon("ctm_diver/ctm_diver_varianta") == (
        "panorama/images/econ/characters/customplayer_ctm_diver_varianta_png.vtex_c"
    )
    assert idx.agent_icon("ctm_sas/ctm_sas_variantf", "ctm_sas") == (
        "panorama/images/econ/characters/customplayer_ctm_sas_png.vtex_c"
    )
    assert idx.agent_icon("tm_leet/tm_leet_variantk", "tm_leet") == (
        "panorama/images/econ/characters/customplayer_tm_leet_varianta_png.vtex_c"
    )

    # Base weapons + all CS2 item aliases.
    assert idx.weapon_icon("ak47").endswith("weapon_ak47_png.vtex_c")
    assert idx.weapon_icon("m4a4").endswith("weapon_m4a1_png.vtex_c")
    assert idx.weapon_icon("glock18").endswith("weapon_glock_png.vtex_c")
    assert idx.weapon_icon("incendiarygrenade").endswith("weapon_incgrenade_png.vtex_c")
    assert idx.weapon_icon("knife_bayonet").endswith("weapon_bayonet_png.vtex_c")
    assert idx.weapon_icon("knife_m9").endswith("weapon_knife_m9_bayonet_png.vtex_c")
    assert idx.weapon_icon("knife_bowie").endswith("weapon_knife_survival_bowie_png.vtex_c")
    assert idx.weapon_icon("knife_navaja").endswith("weapon_knife_gypsy_jackknife_png.vtex_c")
    assert idx.weapon_icon("knife_talon").endswith("weapon_knife_widowmaker_png.vtex_c")
    assert idx.weapon_icon("knife_default_ct").endswith("weapon_knife_png.vtex_c")
    assert idx.weapon_icon("knife_default_t").endswith("weapon_knife_t_png.vtex_c")

    # Weapon skins prefer _light, fall back to _medium when _light is absent.
    assert idx.skin_icon("ak47", "cu_ak47_cobra").endswith("_light_png.vtex_c")
    assert idx.skin_icon("m4a4", "cu_m4a4_howling").endswith("weapon_m4a1_cu_m4a4_howling_light_png.vtex_c")
    assert idx.skin_icon("knife_m9", "am_marble_fade").endswith("_medium_png.vtex_c")

    # Gloves
    assert idx.glove_icon("sporty_gloves", "sporty_purple").endswith("sporty_gloves_sporty_purple_light_png.vtex_c")
    assert idx.glove_icon("motorcycle_gloves", "motorcycle_basic_black").endswith("_light_png.vtex_c")

    # Stickers (exact material path and stem fallback)
    assert idx.sticker_icon("stickers2/crown_foil").endswith("stickers2/crown_foil_png.vtex_c")
    assert idx.sticker_icon("stickers/katowice2014/ibuypower_holo.vmat").endswith("ibuypower_holo_png.vtex_c")

    # Charms (by icon hint, name, and base highlight reel)
    assert idx.charm_icon("kc_db_8ball", icon_hint="econ/keychains/drboom/kc_db_8ball").endswith("kc_db_8ball_png.vtex_c")
    assert idx.charm_icon("kc_cologne2026_ace", base="kc_cologne2026").endswith("kc_cologne2026_png.vtex_c")


def test_builders_filtering_and_category_counts():
    idx = ab.resolve_econ_icons(SAMPLE_VPK_PATHS)
    agents = [
        SimpleNamespace(key="ctm_diver/ctm_diver_varianta", faction="ctm_diver", side="CT", name="Cmdr. Davida | SEAL Frogman", model_path="agents/models/ctm_diver/ctm_diver_varianta.vmdl_c"),
        SimpleNamespace(key="tm_leet/tm_leet_variantk", faction="tm_leet", side="T", name="Elite Muhlik | Elite Crew", model_path="agents/models/tm_leet/tm_leet_variantk.vmdl_c"),
    ]
    weapons = [
        SimpleNamespace(key="ak47", kind="rif", name="AK-47", label="ak47", model_path="weapons/models/ak47/weapon_rif_ak47.vmdl_c"),
        SimpleNamespace(key="m4a4", kind="rif", name="M4A4", label="m4a4", model_path="weapons/models/m4a4/weapon_rif_m4a4.vmdl_c"),
        SimpleNamespace(key="knife_m9", kind="knife", name="M9 Bayonet", label="knife m9", model_path="weapons/models/knife/weapon_knife_m9.vmdl_c"),
    ]
    skins = [
        SimpleNamespace(id=282, name="cu_ak47_cobra", label="Redline", rarity="classified", wear_min=0.1, wear_max=0.7, weapons=("weapon_ak47",)),
        SimpleNamespace(id=309, name="cu_m4a4_howling", label="Howl", rarity="immortal", wear_min=0.0, wear_max=0.4, weapons=("weapon_m4a1",)),
        SimpleNamespace(id=10037, name="sporty_purple", label="Pandora's Box", rarity="extraordinary", wear_min=0.06, wear_max=0.80, weapons=("sporty_gloves",)),
    ]
    stickers = [
        SimpleNamespace(id=37, name="std_crown_foil", label="Crown (Foil)", material="stickers2/crown_foil", finish_type="Foil", collection="Sticker Capsule 2", rarity="legendary", icon=""),
        SimpleNamespace(id=64, name="kat2014_ibuypower_holo", label="iBUYPOWER (Holo)", material="katowice2014/ibuypower_holo", finish_type="Holo", collection="Katowice 2014", rarity="legendary", icon=""),
    ]
    charms = [
        SimpleNamespace(id=78, name="kc_db_8ball", label="8 Ball IGL", collection="Dr. Boom's", rarity="mythical", model="weapons/keychains/drboom/vmdl/kc_db_8ball.vmdl", icon="econ/keychains/drboom/kc_db_8ball", base=""),
    ]

    agent_items = ab.build_agent_items(agents, idx)
    assert len(agent_items) == 2
    assert all(it.icon_vtex and it.icon_key for it in agent_items)
    assert len(ab.filter_items(agent_items, category="ct")) == 1
    assert len(ab.filter_items(agent_items, query="frogman davida")) == 1

    wpn_items = ab.build_weapon_items(weapons, idx)
    assert len(wpn_items) == 3
    assert len(ab.filter_items(wpn_items, category="knives")) == 1
    assert len(ab.filter_items(wpn_items, category="rifles")) == 2

    skin_items = ab.build_weapon_skin_items(skins, weapons, idx)
    assert len(skin_items) == 2  # glove kit excluded from weapon skins
    assert len(ab.filter_items(skin_items, weapon_filter="ak47")) == 1
    assert ab.filter_items(skin_items, query="howl")[0].payload["weapon_key"] == "m4a4"

    glove_items = ab.build_glove_items(skins, idx)
    assert len(glove_items) == 1
    assert glove_items[0].category == "sporty_gloves"

    sticker_items = ab.build_sticker_items(stickers, idx)
    cats = ab.build_categories(ab.TAB_STICKERS, sticker_items)
    counts = ab.category_counts(sticker_items, cats, query="holo")
    assert counts["all"] == 1
    assert counts["holo"] == 1
    assert counts["foil"] == 0

    charm_items = ab.build_charm_items(charms, idx)
    assert len(charm_items) == 1
    charm_cats = ab.build_categories(ab.TAB_CHARMS, charm_items)
    assert any(c.label == "Dr. Boom's" for c in charm_cats)


def test_filter_and_counts_fast_at_12000_stickers():
    items = [
        ab.AssetItem(
            tab=ab.TAB_STICKERS,
            key=f"st_{i}",
            title=f"Sticker Alpha {i} (Holo)" if i % 3 == 0 else f"Sticker Beta {i} (Paper)",
            subtitle="Katowice 2014",
            category="holo" if i % 3 == 0 else "paper",
        )
        for i in range(12000)
    ]
    cats = ab.build_categories(ab.TAB_STICKERS, items)
    t0 = time.perf_counter()
    res = ab.filter_items(items, category="holo", query="alpha 99")
    cnt = ab.category_counts(items, cats, query="alpha 99")
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert res and cnt["holo"] == len(res)
    assert dt_ms < 250.0  # typically ~3-8ms in CPython


@pytest.mark.parametrize(
    "w,h,scale,covered",
    [
        (1920, 1080, 1.0, (0, 0, 0, 0)),
        (1280, 720, 1.0, (60, 24, 240, 48)),
        (1600, 900, 1.5, (0, 0, 0, 0)),
        (900, 600, 1.0, (0, 0, 0, 0)),
    ],
)
def test_compute_layout_geometry_invariants(w: float, h: float, scale: float, covered):
    lay = ab.compute_layout(w, h, scale, covered)
    assert lay.panel.w > 0 and lay.panel.h > 0
    assert len(lay.tab_rects) == 6
    assert [tid for tid, _ in lay.tab_rects] == list(ab.TABS)
    # Header elements stay inside header and do not overlap each other or close.
    for _tid, trect in lay.tab_rects:
        assert lay.header.contains(trect.x + 1, trect.y + 1)
        assert trect.right <= lay.search.x + 1.0
    assert lay.search.right <= lay.header_copy_btn.x + 1.0
    assert lay.header_copy_btn.right <= lay.header_paste_btn.x + 1.0
    assert lay.header_paste_btn.right <= lay.close.x + 1.0
    # Floating 4-island geometry: tightly unified gap between header, gallery, inspector, and bottom dock.
    assert lay.gallery.right <= lay.inspector.x + 1.0
    assert abs((lay.inspector.x - lay.gallery.right) - lay.gap) <= 1.0
    assert abs((lay.header.y - lay.gallery.top) - lay.gap) <= 1.0
    assert abs((lay.gallery.y - lay.dock.top) - lay.gap) <= 1.0
    assert lay.rail.right <= lay.center.x + 1.0
    assert lay.center.right <= lay.gallery.right + 1.0
    # Inspector stage, preview mode toggles, sliders, and action buttons stay inside inspector without overlap.
    assert lay.stage.h > 0 and lay.stage.w > 0
    assert lay.stage.contains(lay.preview_3d_btn.x + 1, lay.preview_3d_btn.y + 1)
    assert lay.stage.contains(lay.preview_icon_btn.x + 1, lay.preview_icon_btn.y + 1)
    assert lay.preview_3d_btn.right <= lay.preview_icon_btn.x + 1.0
    assert len(lay.dock_slots) == 7
    assert lay.primary_btn.y >= lay.inspector.y
    assert lay.wear_slider.top <= lay.meta.y + 20 * lay.scale
    assert lay.grid_cols >= 2
    # Clicking inside the tight gap between gallery and inspector stays inside the hull (no accidental dismiss).
    assert ab.hit_test(lay, lay.gallery.right + lay.gap * 0.5, lay.gallery.y + lay.gallery.h * 0.5) == ("panel", -1)


def test_hit_test_tabs_loadout_board_grid_and_inspector():
    lay = ab.compute_layout(1440, 860, 1.0)
    slots = ab.default_loadout_slots()
    # Make holstered primary occupied with Hold button.
    slots[3] = ab.LoadoutSlot(
        slot_id="holster_primary",
        label="HOLSTERED PRIMARY",
        title="AWP",
        subtitle="Dragon Lore",
        item_key="awp",
        can_hold=True,
        occupied=True,
        holster_slot="primary",
    )

    # Outside & close
    assert ab.hit_test(lay, 2, 2) == ("outside", -1)
    assert ab.hit_test(lay, lay.close.x + 4, lay.close.y + 4) == ("close", -1)

    # All 6 tabs
    for idx, (_tid, trect) in enumerate(lay.tab_rects):
        assert ab.hit_test(lay, trect.x + 4, trect.y + 4) == ("tab", idx)

    # Search box
    assert ab.hit_test(lay, lay.search.x + 4, lay.search.y + 4) == ("search", -1)

    # Loadout toolbar buttons
    for rect, expected in (
        (lay.copy_code_btn, "copy_code"),
        (lay.paste_code_btn, "paste_code"),
        (lay.save_preset_btn, "save_preset"),
        (lay.load_preset_btn, "load_preset"),
    ):
        assert ab.hit_test(lay, rect.x + 4, rect.y + 4, tab=ab.TAB_LOADOUT) == (expected, -1)

    # Loadout Board slot & 1-click Hold button
    slot_rects = ab.loadout_slot_rects(lay, slots, 0.0)
    card3, hold3 = slot_rects[3]
    assert hold3.w > 0
    assert ab.hit_test(lay, card3.x + 8, card3.y + 8, tab=ab.TAB_LOADOUT, loadout_slots=slots) == ("slot", 3)
    assert ab.hit_test(lay, hold3.x + 4, hold3.y + 4, tab=ab.TAB_LOADOUT, loadout_slots=slots) == ("slot_hold", 3)

    # Weapons tab Skins toggle + card hit + Wear/Seed sliders + header Copy/Paste + stage 3D/Icon + Loadout Dock
    assert ab.hit_test(lay, lay.skins_toggle.x + 4, lay.skins_toggle.y + 4, tab=ab.TAB_WEAPONS, show_skins_toggle=True) == ("skins_toggle", -1)
    card0 = ab.grid_card_rect(lay, 0, 0.0)
    assert ab.hit_test(lay, card0.x + 10, card0.y + 10, tab=ab.TAB_WEAPONS, item_count=10) == ("card", 0)
    assert ab.hit_test(lay, lay.wear_slider.x + 10, lay.wear_slider.y + 4, tab=ab.TAB_WEAPONS, show_sliders=True) == ("wear_slider", -1)
    assert ab.hit_test(lay, lay.seed_slider.x + 10, lay.seed_slider.y + 4, tab=ab.TAB_WEAPONS, show_sliders=True) == ("seed_slider", -1)
    assert ab.hit_test(lay, lay.wear_value_box.x + 6, lay.wear_value_box.y + 4, tab=ab.TAB_WEAPONS, show_sliders=True) == ("wear_input", -1)
    assert ab.hit_test(lay, lay.seed_value_box.x + 6, lay.seed_value_box.y + 4, tab=ab.TAB_WEAPONS, show_sliders=True) == ("seed_input", -1)
    assert ab.hit_test(lay, lay.wear_value_box.x + 6, lay.wear_value_box.y + 4, tab=ab.TAB_AGENTS, show_sliders=False) != ("wear_input", -1)
    assert ab.hit_test(lay, lay.header_copy_btn.x + 6, lay.header_copy_btn.y + 4, tab=ab.TAB_WEAPONS) == ("header_copy", -1)
    assert ab.hit_test(lay, lay.header_paste_btn.x + 6, lay.header_paste_btn.y + 4, tab=ab.TAB_WEAPONS) == ("header_paste", -1)
    assert ab.hit_test(lay, lay.preview_3d_btn.x + 4, lay.preview_3d_btn.y + 4, tab=ab.TAB_WEAPONS) == ("preview_3d", -1)
    assert ab.hit_test(lay, lay.preview_icon_btn.x + 4, lay.preview_icon_btn.y + 4, tab=ab.TAB_WEAPONS) == ("preview_icon", -1)
    assert ab.hit_test(lay, lay.stage.x + 10, lay.stage.y + 10, tab=ab.TAB_WEAPONS) == ("stage", -1)
    for d_idx, drect in enumerate(lay.dock_slots):
        assert ab.hit_test(lay, drect.x + 4, drect.y + 4, tab=ab.TAB_WEAPONS) == ("dock_slot", d_idx)
    assert ab.hit_test(lay, lay.secondary_btn.x + 6, lay.secondary_btn.y + 6, tab=ab.TAB_WEAPONS, has_secondary=True) == ("secondary_btn", -1)
    assert ab.hit_test(lay, lay.secondary_btn.x + 6, lay.secondary_btn.y + 6, tab=ab.TAB_AGENTS, has_secondary=False) == ("primary_btn", -1)
    assert ab.hit_test(lay, lay.primary_btn.x + 6, lay.primary_btn.y + 6, tab=ab.TAB_WEAPONS, has_secondary=True) == ("primary_btn", -1)


def test_scroll_and_slider_math():
    lay = ab.compute_layout(1280, 720, 1.0)
    total_h = ab.grid_total_height(lay, 100)
    assert total_h > lay.grid.h
    bar = ab.thumb(lay.grid, total_h, 0.0, lay.scale)
    assert bar is not None
    # Dragging thumb halfway down moves scroll near halfway.
    mid_top = lay.grid.top - (lay.grid.h - bar.h) * 0.5
    mid_scroll = ab.scroll_for_thumb(lay.grid, total_h, lay.scale, mid_top)
    assert mid_scroll == pytest.approx(ab.max_scroll(total_h, lay.grid.h) * 0.5, rel=1e-3)
    # Slider fraction clamps cleanly to [0, 1].
    assert ab.slider_fraction(lay.wear_slider, lay.wear_slider.x - 10) == 0.0
    assert ab.slider_fraction(lay.wear_slider, lay.wear_slider.right + 10) == 1.0
    assert ab.slider_fraction(lay.wear_slider, lay.wear_slider.x + lay.wear_slider.w * 0.25) == pytest.approx(0.25)


def test_tab_order_smart_default_and_slot_navigation():
    assert ab.TABS[0] == ab.TAB_AGENTS
    assert ab.TABS[-1] == ab.TAB_LOADOUT
    assert ab.default_initial_tab(False) == (ab.TAB_AGENTS, False)
    assert ab.default_initial_tab(True) == (ab.TAB_WEAPONS, True)
    assert ab.slot_target_tab("agent") == ab.TAB_AGENTS
    assert ab.slot_target_tab("gloves") == ab.TAB_GLOVES
    assert ab.slot_target_tab("held") == ab.TAB_WEAPONS
    assert ab.slot_target_tab("holster_primary") == ab.TAB_WEAPONS
    assert ab.slot_target_tab("gear") == ""
    assert ab.slot_placeholder_tag("holster_primary") == "BACK"

    lay = ab.compute_layout(1440, 860, 1.0)
    # Inspector stage stays balanced (never stretched taller than its own width).
    assert lay.stage.h <= lay.stage.w
    # Hidden header_paste when show_gen_btn=False falls through cleanly.
    assert ab.hit_test(lay, lay.header_paste_btn.x + 6, lay.header_paste_btn.y + 4, tab=ab.TAB_LOADOUT, show_gen_btn=False) == ("panel", -1)


def test_item_badges_equipped_matching_and_dock_labels():
    slots = [
        ab.LoadoutSlot("agent", "AGENT", "D Squadron Officer", "NZSAS", item_key="ctm_sas/ctm_sas_variantg", occupied=True),
        ab.LoadoutSlot("gloves", "GLOVES", "Vice", "Sport Gloves · Wear 0.05", item_key="sporty_blue_pink", occupied=True),
        ab.LoadoutSlot("held", "HELD WEAPON", "AK-47", "Bloodsport · Wear 0.04", item_key="ak47", occupied=True, is_held=True),
    ]
    agent_it = ab.AssetItem(ab.TAB_AGENTS, "ctm_sas/ctm_sas_variantg", "D Squadron Officer", "NZSAS", side="CT")
    skin_it = ab.AssetItem(
        ab.TAB_WEAPONS, "skin:ak47:gs_ak47_bloodsport", "AK-47 | Bloodsport", "Covert",
        category="rifles", payload={"kind": "skin", "weapon_key": "ak47", "kit_label": "Bloodsport", "rarity": "ancient"},
    )
    glove_it = ab.AssetItem(
        ab.TAB_GLOVES, "sporty_blue_pink", "Vice", "Sport Gloves",
        category="sporty_gloves", payload={"kind": "glove"},
    )
    other_it = ab.AssetItem(
        ab.TAB_WEAPONS, "skin:ak47:cu_ak47_asiimov", "AK-47 | Asiimov", "Covert",
        category="rifles", payload={"kind": "skin", "weapon_key": "ak47", "kit_label": "Asiimov", "rarity": "ancient"},
    )
    assert ab.item_badge(agent_it) == "CT"
    assert ab.item_badge(skin_it) == "COVERT"
    assert ab.split_card_title("AK-47 | Bloodsport") == ("AK-47", "Bloodsport")
    assert ab.split_card_title("Sir Bloody Darryl", "T") == ("T", "Sir Bloody Darryl")
    assert ab.item_badge(glove_it) == "GLOVES"
    assert ab.is_item_equipped(agent_it, slots)
    assert ab.is_item_equipped(skin_it, slots)
    assert ab.is_item_equipped(glove_it, slots)
    assert not ab.is_item_equipped(other_it, slots)
    assert ab.dock_slot_short_title(slots[0]) == "D Squadron Officer"
    assert ab.dock_slot_short_title(slots[2]) == "Bloodsport"
    assert ab.dock_slot_short_title(ab.default_loadout_slots()[-1]) == "Gear"


def test_clickable_slider_numeric_editing_and_parsing():
    # Layout keeps both clickable numeric value boxes cleanly inside the inspector with zero edge clip.
    for w, h, sc in ((1920, 1080, 1.0), (1280, 720, 1.0), (1600, 900, 1.5), (900, 600, 1.0)):
        lay = ab.compute_layout(w, h, sc)
        assert lay.wear_value_box.w > 0 and lay.wear_value_box.h > 0
        assert lay.seed_value_box.w > 0 and lay.seed_value_box.h > 0
        assert lay.wear_value_box.right <= lay.inspector.right - lay.pad + 0.5
        assert lay.seed_value_box.right <= lay.inspector.right - lay.pad + 0.5
        assert lay.wear_value_box.y > lay.wear_slider.y
        assert lay.seed_value_box.y > lay.seed_slider.y

    # Wear formatting preserves 3 decimals normally and 4th decimal when typed (e.g. low-float 0.0015).
    assert ab.format_wear_value(0.08) == "0.080"
    assert ab.format_wear_value(0.0) == "0.000"
    assert ab.format_wear_value(0.0015) == "0.0015"
    assert ab.format_wear_value(1.5) == "1.000"

    # Keystroke filtering rejects letters and duplicate decimal points, converts comma -> dot.
    buf = ""
    for ch in ("a", ".", "0", "0", "1", ".", "5", "x"):
        buf = ab.sanitize_numeric_edit(buf, ch, allow_decimal=True)
    assert buf == "0.0015"
    assert ab.sanitize_numeric_edit("0", ",", allow_decimal=True) == "0."
    assert ab.sanitize_numeric_edit("66", ".", allow_decimal=False) == "66"
    assert ab.sanitize_numeric_edit("66", "1", allow_decimal=False) == "661"

    # Wear & Seed parsers clamp cleanly and fall back on empty/invalid text.
    assert ab.parse_wear_input("0.0015", fallback=0.08) == pytest.approx(0.0015)
    assert ab.parse_wear_input(".07", fallback=0.08) == pytest.approx(0.07)
    assert ab.parse_wear_input("0,15", fallback=0.08) == pytest.approx(0.15)
    assert ab.parse_wear_input("2.5", fallback=0.08) == pytest.approx(1.0)
    assert ab.parse_wear_input("", fallback=0.08) == pytest.approx(0.08)
    assert ab.parse_wear_input(".", fallback=0.08) == pytest.approx(0.08)

    assert ab.parse_seed_input("661", fallback=0, max_seed=1000) == 661
    assert ab.parse_seed_input("9999", fallback=0, max_seed=1000) == 1000
    assert ab.parse_seed_input("54321", fallback=0, max_seed=100000) == 54321
    assert ab.parse_seed_input("", fallback=42, max_seed=1000) == 42
