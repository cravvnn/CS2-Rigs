"""Unit tests for cs2_rigs.asset_browser auto-return to Loadout workflow (mocked bpy)."""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

import pytest

from core import assetbrowse as ab


def _load_asset_browser(monkeypatch):
    """Import cs2_rigs.asset_browser with lightweight fake bpy/gpu/sibling modules."""
    repo_root = str(Path(__file__).resolve().parents[1])
    if repo_root not in sys.path:
        monkeypatch.syspath_prepend(repo_root)

    for mod_name in list(sys.modules):
        if mod_name == "cs2_rigs" or mod_name.startswith("cs2_rigs."):
            monkeypatch.delitem(sys.modules, mod_name, raising=False)

    fake_bpy = types.ModuleType("bpy")
    fake_bpy.types = types.SimpleNamespace(
        Context=object,
        Image=object,
        Object=object,
        Operator=object,
        SpaceView3D=types.SimpleNamespace(draw_handler_add=lambda *a, **k: None, draw_handler_remove=lambda *a, **k: None),
    )
    fake_bpy.app = types.SimpleNamespace(handlers=types.SimpleNamespace(load_pre=[]))
    fake_bpy.props = types.SimpleNamespace(StringProperty=lambda **k: None)
    fake_bpy.utils = types.SimpleNamespace(register_class=lambda cls: None, unregister_class=lambda cls: None)
    fake_bpy.ops = types.SimpleNamespace(cs2rig=types.SimpleNamespace(browse_assets=lambda *a, **k: {"FINISHED"}))
    fake_bpy.data = types.SimpleNamespace(images=[])

    fake_gpu = types.ModuleType("gpu")
    fake_gpu_extras = types.ModuleType("gpu_extras")
    fake_gpu_batch = types.ModuleType("gpu_extras.batch")
    fake_gpu_batch.batch_for_shader = lambda *a, **k: None

    monkeypatch.setitem(sys.modules, "bpy", fake_bpy)
    monkeypatch.setitem(sys.modules, "bpy.app", fake_bpy.app)
    monkeypatch.setitem(sys.modules, "bpy.app.handlers", types.SimpleNamespace(persistent=lambda fn: fn))
    monkeypatch.setitem(sys.modules, "bpy.props", fake_bpy.props)
    monkeypatch.setitem(sys.modules, "gpu", fake_gpu)
    monkeypatch.setitem(sys.modules, "gpu_extras", fake_gpu_extras)
    monkeypatch.setitem(sys.modules, "gpu_extras.batch", fake_gpu_batch)

    pkg = types.ModuleType("cs2_rigs")
    pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "cs2_rigs")]
    pkg._fill_clips = lambda ctx: None
    pkg._sync_to_scene = lambda ctx: None
    monkeypatch.setitem(sys.modules, "cs2_rigs", pkg)

    state = {
        "rig": None,
        "held_weapon": None,
        "standalone_weapon": None,
        "holstered": [],
        "worn_glove": None,
        "skin": None,
        "stickers": [],
        "charms": [],
    }

    fake_clip_browser = types.ModuleType("cs2_rigs.clip_browser")
    fake_clip_browser.COLORS = {"panel": (0, 0, 0, 1), "text": (1, 1, 1, 1), "dim": (0.7, 0.7, 0.7, 1)}
    fake_clip_browser.Painter = object
    fake_clip_browser._PASS = set()
    fake_clip_browser.close_browser = lambda: None
    monkeypatch.setitem(sys.modules, "cs2_rigs.clip_browser", fake_clip_browser)

    fake_econ = types.ModuleType("cs2_rigs.econ_icons")
    fake_econ.EconIconWorker = object
    fake_econ.cancel_all = lambda: None
    monkeypatch.setitem(sys.modules, "cs2_rigs.econ_icons", fake_econ)

    fake_studio = types.ModuleType("cs2_rigs.studio_browser")
    fake_studio.close_browser = lambda: None
    monkeypatch.setitem(sys.modules, "cs2_rigs.studio_browser", fake_studio)

    fake_session = types.ModuleType("cs2_rigs.session")
    fake_session.Session = object
    monkeypatch.setitem(sys.modules, "cs2_rigs.session", fake_session)

    fake_rig = types.ModuleType("cs2_rigs.rig")
    fake_rig.build = lambda arm: None
    monkeypatch.setitem(sys.modules, "cs2_rigs.rig", fake_rig)

    fake_importer = types.ModuleType("cs2_rigs.importer")
    fake_importer.AGENT_KEY_PROP = "cs2rig_agent_key"
    fake_importer.INSTANCE_PROP = "cs2rig_instance"
    fake_importer.find_character_rig = lambda ctx: state["rig"]
    fake_importer.find_agent_armature = lambda ctx: state["rig"]
    fake_importer.is_viewmodel_arms = lambda r: False
    fake_importer.held_weapon_root = lambda r: state["held_weapon"]
    fake_importer.find_standalone_weapon = lambda ctx: state["standalone_weapon"]
    fake_importer.find_weapon_target = lambda ctx: state["held_weapon"] or state["standalone_weapon"]
    fake_importer.weapon_key = lambda obj: obj.get("weapon_key", "") if obj else ""

    def _import_agent(ctx, sess, agent):
        rig = {"name": agent.key, "cs2rig_agent_key": agent.key}
        state["rig"] = rig
        return rig

    def _attach_weapon(ctx, sess, rig, weapon):
        w = {"weapon_key": weapon.key}
        state["held_weapon"] = w
        return w

    def _import_weapon(ctx, sess, weapon):
        w = {"weapon_key": weapon.key}
        state["standalone_weapon"] = w
        return w

    fake_importer.import_agent = _import_agent
    fake_importer.attach_weapon = _attach_weapon
    fake_importer.import_weapon = _import_weapon
    monkeypatch.setitem(sys.modules, "cs2_rigs.importer", fake_importer)

    fake_gloves = types.ModuleType("cs2_rigs.gloves")
    fake_gloves.worn_glove_settings = lambda r: state["worn_glove"]
    fake_gloves.apply_gloves = lambda ctx, sess, rig, kit, wear, seed: state.__setitem__("worn_glove", (kit.name, wear, seed))
    fake_gloves.remove_gloves = lambda rig: state.__setitem__("worn_glove", None)
    monkeypatch.setitem(sys.modules, "cs2_rigs.gloves", fake_gloves)

    fake_paint = types.ModuleType("cs2_rigs.paint")
    fake_paint.worn_skin_settings = lambda obj: state["skin"]
    fake_paint.apply_skin = lambda ctx, sess, target, kit, wear, seed: state.__setitem__("skin", (kit.name, wear, seed))
    fake_paint.remove_skin = lambda target: state.__setitem__("skin", None)
    monkeypatch.setitem(sys.modules, "cs2_rigs.paint", fake_paint)

    fake_attachments = types.ModuleType("cs2_rigs.attachments")
    fake_attachments.HOLSTER_SLOT_PROP = "cs2rig_holster_slot"
    fake_attachments.HOLSTER_KEY_PROP = "cs2rig_holster_key"
    fake_attachments.holstered_roots = lambda r: list(state["holstered"])

    def _holster(sess, ctx, agent, weapon, hslot, replace=False):
        if replace:
            state["holstered"] = [h for h in state["holstered"] if h.get("cs2rig_holster_slot") != hslot]
        entry = {"cs2rig_holster_slot": hslot, "cs2rig_holster_key": weapon.key}
        state["holstered"].append(entry)
        return entry

    fake_attachments.holster_weapon_root = _holster
    fake_attachments.attach_charm = lambda sess, ctx, target, charm, pattern=0: state["charms"].append((charm.name, pattern))
    fake_attachments.remove_charm = lambda target: state["charms"].clear()
    monkeypatch.setitem(sys.modules, "cs2_rigs.attachments", fake_attachments)

    fake_stickers = types.ModuleType("cs2_rigs.stickers")
    fake_stickers.MAX_SLOTS = 5

    class _AppliedSticker:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    fake_stickers.AppliedSticker = _AppliedSticker
    fake_stickers.applied_stickers = lambda target: list(state["stickers"])
    fake_stickers.apply_stickers_batch = lambda sess, target, updated, replace_all=True: state.__setitem__("stickers", list(updated))
    fake_stickers.clear_stickers = lambda target: state["stickers"].clear()
    monkeypatch.setitem(sys.modules, "cs2_rigs.stickers", fake_stickers)

    fake_loadouts = types.ModuleType("cs2_rigs.loadouts")
    fake_loadouts.preset_store = lambda: types.SimpleNamespace(load=lambda: {}, save=lambda p: None, get=lambda n: None, delete=lambda n: False)
    monkeypatch.setitem(sys.modules, "cs2_rigs.loadouts", fake_loadouts)

    fake_props = types.ModuleType("cs2_rigs.props")
    fake_props.DEFUSER_KEY = "defuser"
    fake_props.prop_roots = lambda: []
    fake_props.prop_key = lambda r: ""
    monkeypatch.setitem(sys.modules, "cs2_rigs.props", fake_props)

    browser_mod = importlib.import_module("cs2_rigs.asset_browser")
    return browser_mod, state


def _make_browser_and_context(browser_mod):
    agent = types.SimpleNamespace(key="ctm_diver/ctm_diver_variantb", faction="ctm_diver", side="CT", name="Lt. Cmdr. Ricksaw | NSWC SEAL")
    weapon = types.SimpleNamespace(key="ak47", kind="rif", name="AK-47", label="ak47")
    skin_kit = types.SimpleNamespace(id=282, name="cu_ak47_cobra", label="Redline", rarity="classified", wear_min=0.1, wear_max=0.7, weapons=("weapon_ak47",))
    glove_kit = types.SimpleNamespace(id=10037, name="sporty_purple", label="Pandora's Box", rarity="extraordinary", wear_min=0.06, wear_max=0.8, weapons=("sporty_gloves",))
    sticker_kit = types.SimpleNamespace(id=37, name="std_crown_foil", label="Crown (Foil)", material="stickers2/crown_foil", finish_type="Foil", collection="Capsule", rarity="legendary", icon="")
    charm_obj = types.SimpleNamespace(id=78, name="kc_db_8ball", label="8 Ball IGL", collection="Dr. Boom's", rarity="mythical", model="m.vmdl", icon="", base="")

    sess = types.SimpleNamespace(
        agent=lambda k: agent,
        agent_by_key=lambda k: agent if k == agent.key else None,
        agents_list=lambda: [agent],
        weapon_by_key=lambda k: weapon if k == "ak47" else None,
        kit_by_name=lambda k: {"cu_ak47_cobra": skin_kit, "sporty_purple": glove_kit}.get(k),
        sticker_by_name=lambda k: sticker_kit if k == "std_crown_foil" else None,
        charm_by_name=lambda k: charm_obj if k == "kc_db_8ball" else None,
    )
    idx = ab.EconIconIndex()
    browser = browser_mod.AssetBrowser(
        icon_index=idx,
        agent_items=[ab.AssetItem(tab=ab.TAB_AGENTS, key=agent.key, title="Ricksaw", subtitle="CT", payload={"agent_key": agent.key})],
        weapon_items=[ab.AssetItem(tab=ab.TAB_WEAPONS, key="ak47", title="AK-47", subtitle="Rifle", payload={"weapon_key": "ak47", "holster_slot": "primary"})],
        skin_items=[ab.AssetItem(tab=ab.TAB_WEAPONS, key="ak47:cu_ak47_cobra", title="Redline", subtitle="AK-47", payload={"kind": "skin", "weapon_key": "ak47", "kit_name": "cu_ak47_cobra"})],
        glove_items=[ab.AssetItem(tab=ab.TAB_GLOVES, key="sporty_purple", title="Pandora's Box", subtitle="Sport Gloves", payload={"kind": "glove", "kit_name": "sporty_purple"})],
        sticker_items=[ab.AssetItem(tab=ab.TAB_STICKERS, key="std_crown_foil", title="Crown (Foil)", subtitle="Foil", payload={"kind": "sticker", "kit_name": "std_crown_foil"})],
        charm_items=[ab.AssetItem(tab=ab.TAB_CHARMS, key="kc_db_8ball", title="8 Ball IGL", subtitle="Dr. Boom's", payload={"kind": "charm", "charm_name": "kc_db_8ball"})],
        sess=sess,
        tab=ab.TAB_AGENTS,
    )
    ctx = types.SimpleNamespace(window_manager=types.SimpleNamespace(cs2rig_auto_rig=False, windows=()))
    return browser, ctx


def test_direct_tab_equip_stays_for_live_3d_audition_and_marks_preview_dirty(monkeypatch):
    browser_mod, state = _load_asset_browser(monkeypatch)
    b, ctx = _make_browser_and_context(browser_mod)

    # 1. Import Agent directly on Agents tab -> stays on Agents for live 3D auditioning, updates Loadout Dock, enables 3D preview.
    b.switch_tab(ab.TAB_AGENTS)
    b.shown = b.agent_items[0]
    b.return_to_loadout = False
    b._preview_dirty = False
    assert browser_mod._run_primary_action(ctx, b) is True
    assert b.tab == ab.TAB_AGENTS
    assert b.preview_mode == "3d"
    assert b._preview_dirty is True
    assert b.loadout_slots[0].occupied and b.loadout_slots[0].slot_id == "agent"

    # 2. Direct Gloves tab -> Put On Gloves -> stays on Gloves, updates Loadout Dock & dirties 3D preview.
    b.switch_tab(ab.TAB_GLOVES)
    b.shown = b.glove_items[0]
    b._preview_dirty = False
    assert browser_mod._run_primary_action(ctx, b) is True
    assert b.tab == ab.TAB_GLOVES
    assert b._preview_dirty is True
    assert state["worn_glove"] is not None

    # 3. Direct Weapons tab -> Hold Weapon -> stays on Weapons, updates Loadout Dock & dirties 3D preview.
    b.skins_mode = False
    b.switch_tab(ab.TAB_WEAPONS)
    b.shown = b.weapon_items[0]
    b._preview_dirty = False
    assert browser_mod._run_primary_action(ctx, b) is True
    assert b.tab == ab.TAB_WEAPONS
    assert b._preview_dirty is True
    assert state["held_weapon"] == {"weapon_key": "ak47"}

    # 4. Direct Weapons tab (Skins mode) -> Apply Skin -> stays on Weapons so user can audition skins live.
    b.skins_mode = True
    b.switch_tab(ab.TAB_WEAPONS)
    b.shown = b.skin_items[0]
    b._preview_dirty = False
    assert browser_mod._run_primary_action(ctx, b) is True
    assert b.tab == ab.TAB_WEAPONS
    assert b._preview_dirty is True
    assert state["skin"] is not None and state["skin"][0] == "cu_ak47_cobra"

    # 5. Direct Weapons tab -> Holster Weapon (secondary) -> stays on Weapons & updates Back slot.
    b.skins_mode = False
    b.switch_tab(ab.TAB_WEAPONS)
    b.shown = b.weapon_items[0]
    b._preview_dirty = False
    assert browser_mod._run_secondary_action(ctx, b) is True
    assert b.tab == ab.TAB_WEAPONS
    assert b._preview_dirty is True
    assert any(h["cs2rig_holster_slot"] == "primary" for h in state["holstered"])

    # 6. Direct Charms tab -> Attach Charm -> stays on Charms & updates 3D preview.
    b.switch_tab(ab.TAB_CHARMS)
    b.shown = b.charm_items[0]
    b._preview_dirty = False
    assert browser_mod._run_primary_action(ctx, b) is True
    assert b.tab == ab.TAB_CHARMS
    assert b._preview_dirty is True
    assert len(state["charms"]) == 1

    # 7. Picking via Loadout Board slot (return_to_loadout=True) still cleanly returns to Loadout tab.
    glove_slot = next(sl for sl in b.loadout_slots if sl.slot_id == "gloves")
    assert b.open_slot_picker(ctx, glove_slot, return_to_loadout=True) is True
    assert b.tab == ab.TAB_GLOVES
    b.shown = b.glove_items[0]
    assert browser_mod._run_primary_action(ctx, b) is True
    assert b.tab == ab.TAB_LOADOUT
    assert b.loadout_slots[b.selected_slot].slot_id == "gloves"


def test_stickers_stays_on_stickers_tab_unless_return_to_loadout_set(monkeypatch):
    browser_mod, state = _load_asset_browser(monkeypatch)
    b, ctx = _make_browser_and_context(browser_mod)
    state["rig"] = {"name": "agent", "cs2rig_agent_key": "ctm_diver/ctm_diver_variantb"}
    state["held_weapon"] = {"weapon_key": "ak47"}

    # Manual click on Stickers tab -> stays on Stickers tab so placing 4-5 stickers in a row is smooth.
    b.return_to_loadout = False
    b.switch_tab(ab.TAB_STICKERS)
    b.shown = b.sticker_items[0]
    assert browser_mod._run_primary_action(ctx, b) is True
    assert b.tab == ab.TAB_STICKERS
    assert len(state["stickers"]) == 1

    # Explicit return_to_loadout=True -> returns to Loadout.
    b.return_to_loadout = True
    b.return_slot_id = "held"
    assert browser_mod._run_primary_action(ctx, b) is True
    assert b.tab == ab.TAB_LOADOUT
    assert b.loadout_slots[b.selected_slot].slot_id == "held"


def test_standalone_weapon_import_without_rig_stays_on_weapons_tab(monkeypatch):
    browser_mod, state = _load_asset_browser(monkeypatch)
    b, ctx = _make_browser_and_context(browser_mod)
    assert state["rig"] is None

    # No rig in scene & return_to_loadout=False -> stays on Weapons tab cleanly.
    b.return_to_loadout = False
    b.skins_mode = False
    b.switch_tab(ab.TAB_WEAPONS)
    b.shown = b.weapon_items[0]
    assert browser_mod._run_primary_action(ctx, b) is True
    assert b.tab == ab.TAB_WEAPONS
    assert state["standalone_weapon"] == {"weapon_key": "ak47"}

    # With return_to_loadout=True (clicked empty Held Weapon slot on Loadout board) -> returns to Loadout.
    b.return_to_loadout = True
    b.return_slot_id = "held"
    assert browser_mod._run_primary_action(ctx, b) is True
    assert b.tab == ab.TAB_LOADOUT
    assert b.loadout_slots[b.selected_slot].slot_id == "held"


def test_loadout_holster_slot_pick_holsters_knife_pistol_primary_without_replacing_held(monkeypatch):
    browser_mod, state = _load_asset_browser(monkeypatch)
    b, ctx = _make_browser_and_context(browser_mod)
    class _FakeObj(dict):
        name = "ctm_fbi_variantb.skeleton"

    state["rig"] = _FakeObj(cs2rig_agent_key="ctm_fbi/ctm_fbi_variantb")
    state["held_weapon"] = _FakeObj(weapon_key="aug")

    weapons_by_key = {
        "aug": types.SimpleNamespace(key="aug", name="AUG", label="AUG", kind="rif"),
        "knife_butterfly": types.SimpleNamespace(key="knife_butterfly", name="Butterfly Knife", label="Butterfly Knife", kind="knife"),
        "usp_silencer": types.SimpleNamespace(key="usp_silencer", name="USP-S", label="USP-S", kind="pist"),
    }
    b.sess.weapon_by_key = lambda k: weapons_by_key.get(k)
    b.sess.kit_by_name = lambda n: types.SimpleNamespace(name=n, label="Doppler (Ruby)", rarity="ancient")

    knives_item = ab.AssetItem(
        tab=ab.TAB_WEAPONS,
        key="knife_butterfly",
        title="Butterfly Knife",
        subtitle="Knife",
        category="knives",
        payload={"weapon_key": "knife_butterfly", "holster_slot": "knife"},
    )
    knife_skin_item = ab.AssetItem(
        tab=ab.TAB_WEAPONS,
        key="knife_butterfly::am_ruby_marbleized",
        title="Doppler (Ruby)",
        subtitle="Butterfly Knife",
        category="knives",
        payload={"kind": "skin", "weapon_key": "knife_butterfly", "kit_name": "am_ruby_marbleized", "holster_slot": "knife"},
    )
    pistol_item = ab.AssetItem(
        tab=ab.TAB_WEAPONS,
        key="usp_silencer",
        title="USP-S",
        subtitle="Pistol",
        category="pistols",
        payload={"weapon_key": "usp_silencer", "holster_slot": "pistol"},
    )
    b.weapon_items = [knives_item, pistol_item]
    b.skin_items = [knife_skin_item]
    b.refresh_scene_state(ctx)
    b.weapon_filter_only = True  # Even if Only Held Weapon was toggled on!

    # 1. Click empty HOLSTERED KNIFE slot on Loadout board -> jumps to Weapons filtered to knives.
    knife_slot = next(sl for sl in b.loadout_slots if sl.slot_id == "holster_knife")
    assert b.open_slot_picker(ctx, knife_slot) is True
    assert b.tab == ab.TAB_WEAPONS
    assert b.category == "knives"
    assert b.weapon_filter_only is False
    assert b.pending_holster_slot() == "knife"
    assert b.primary_label() == "Holster Skin (Belt)"
    assert b.secondary_label() == "Hold with Skin"

    # 2. Pick Butterfly Knife | Doppler (Ruby) -> holsters onto belt ('knife'), paints skin, NEVER replaces Held AUG!
    b.shown = knife_skin_item
    assert browser_mod._run_primary_action(ctx, b) is True
    assert b.tab == ab.TAB_LOADOUT
    assert state["held_weapon"] == {"weapon_key": "aug"}  # Held weapon preserved!
    assert any(h["cs2rig_holster_slot"] == "knife" and h["cs2rig_holster_key"] == "knife_butterfly" for h in state["holstered"])
    assert state["skin"] is not None and state["skin"][0] == "am_ruby_marbleized"

    # 3. Click empty HOLSTERED PISTOL slot -> jumps to Weapons filtered to pistols -> holsters USP-S on hip.
    pistol_slot = next(sl for sl in b.loadout_slots if sl.slot_id == "holster_pistol")
    assert b.open_slot_picker(ctx, pistol_slot) is True
    assert b.pending_holster_slot() == "pistol"
    b.skins_mode = False
    b.refilter()
    b.shown = pistol_item
    assert b.primary_label() == "Holster (Hip)"
    assert browser_mod._run_primary_action(ctx, b) is True
    assert state["held_weapon"] == {"weapon_key": "aug"}
    assert any(h["cs2rig_holster_slot"] == "pistol" and h["cs2rig_holster_key"] == "usp_silencer" for h in state["holstered"])
    assert any(h["cs2rig_holster_slot"] == "knife" and h["cs2rig_holster_key"] == "knife_butterfly" for h in state["holstered"])
