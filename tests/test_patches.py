"""Unit tests for cs2_rigs.core.patches (Blender-free)."""

from __future__ import annotations

import json
import math
from pathlib import Path

from core import patches as pt

PATCH_ITEMS_GAME = {
    "items_game": {
        "sticker_kits": {
            "4550": {
                "name": "patch_banana",
                "item_name": "#PatchKit_patch_banana",
                "patch_material": "case01/patch_banana",
                "item_rarity": "mythical",
            },
            "4551": {
                "name": "patch_boss",
                "item_name": "#PatchKit_patch_boss",
                "patch_material": "case01/patch_boss",
                "item_rarity": "legendary",
            },
            "5126": {
                "name": "stockh2021_teampatch_faze_gold",
                "item_name": "#StickerKit_stockh2021_team_faze_gold",
                "patch_material": "stockh2021/patch_faze_gold",
                "item_rarity": "mythical",
                "tournament_event_id": "18",
                "tournament_team_id": "61",
            },
            "76": {
                "name": "comm01_howling_dawn",
                "item_name": "#StickerKit_comm01_howling_dawn",
                "sticker_material": "community01/howling_dawn",
                "item_rarity": "immortal",
            },
            "901": {
                "name": "patch_missing",
                "item_name": "#PatchKit_patch_missing",
                "patch_material": "case99/patch_missing",
                "item_rarity": "rare",
            },
        }
    }
}

PATCH_ENGLISH = {
    "patchkit_patch_banana": "Crazy Banana",
    "patchkit_patch_boss": "Boss",
    "stickerkit_stockh2021_team_faze_gold": "FaZe Clan (Gold) | Stockholm 2021",
    "csgo_tournament_event_name_18": "PGL Stockholm 2021",
}

PATCH_PACKAGE_PATHS = [
    "patches/case01/patch_banana.vmat_c",
    "patches/case01/patch_boss.vmat_c",
    "patches/stockh2021/patch_faze_gold.vmat_c",
    "panorama/images/econ/patches/case01/patch_banana_png.vtex_c",
]

BODY_VMAT = {
    "F_PATCHES": 1,
    "g_bEnablePatch0": 1,
    "g_bEnablePatch1": 0,
    "g_bEnablePatch2": 0,
    "g_vPatch0Offset": (-0.162, 0.2574, 0.0, 0.0),
    "g_flPatch0Rotation": 0.0,
    "g_flPatch0Scale": 10.101498,
    "g_flPatch0Squash": 0.895,
    "g_flPatch0BackingScale": 1.239978,
    "g_tPatch0": "patches/case01/patch_teamstitch_ct_psd_242a5ddb.vtex",
    "g_tPatch0Backing": "materials/default/patches/patch_backing_default_psd_1a8dc6eb.vtex",
    "g_vPatch1Offset": (0.294, 0.235, 0.0, 0.0),
    "g_flPatch1Rotation": 0.06,
    "g_flPatch1Scale": 17.545147,
    "g_flPatch1Squash": 1.2,
    "g_flPatch1BackingScale": 0.0,
    "g_tPatch1": "patches/case01/patch_teamstitch_ct_psd_242a5ddb.vtex",
    "g_tPatch1Backing": "materials/default/patches/patch_backing_default_psd_1a8dc6eb.vtex",
    "g_flPatch2Scale": 0.0,
}

PATCH_VMAT = {
    "F_PATCHES": 1,
    "F_TRANSLUCENT": 1,
    "g_flPatch0Scale": 1.206,
    "g_flPatch0Rotation": 0.0,
    "g_flPatch0Squash": 1.0,
    "g_flPatch0BackingScale": 0.0,
    "g_vPatch0Offset": (0.0, 0.054, 0.0, 0.0),
    "g_tPatch0": "patches/case01/patch_banana_psd_4b95f6fb.vtex",
    "g_tPatch0Backing": "materials/default/patches/patch_backing_default_psd_1a8dc6eb.vtex",
    "g_tColor": "patches/shared/patch_inspect_color_psd_7b6670d1.vtex",
    "g_tNormal": "patches/shared/patch_inspect_normal_psd_983186e4.vtex",
    "g_tAmbientOcclusion": "materials/default/default_ao_tga_559f1ac6.vtex",
    "g_tMetalness": "materials/default/default_metal_tga_dbfb4d6e.vtex",
}


def test_patch_kits_reads_patch_materials_only():
    kits = pt.patch_kits(PATCH_ITEMS_GAME, PATCH_ENGLISH, PATCH_PACKAGE_PATHS)
    assert [kit.name for kit in kits] == ["patch_boss", "patch_banana", "stockh2021_teampatch_faze_gold"]
    banana = next(kit for kit in kits if kit.name == "patch_banana")
    assert banana.label == "Crazy Banana"
    assert banana.material == "case01/patch_banana"
    assert banana.vmat_path == "patches/case01/patch_banana.vmat"
    assert banana.collection == "Patch Pack"
    assert banana.icon == "panorama/images/econ/patches/case01/patch_banana_png.vtex_c"


def test_patch_kits_uses_localisation_and_collections():
    kits = pt.patch_kits(PATCH_ITEMS_GAME, PATCH_ENGLISH, None)
    boss = next(kit for kit in kits if kit.name == "patch_boss")
    assert boss.label == "Boss"
    faze = next(kit for kit in kits if kit.name == "stockh2021_teampatch_faze_gold")
    assert faze.label == "FaZe Clan (Gold) | Stockholm 2021"
    assert faze.tournament_id == 18
    assert faze.collection == "PGL Stockholm 2021"


def test_patch_kits_without_package_paths_lists_every_patch():
    kits = pt.patch_kits(PATCH_ITEMS_GAME, PATCH_ENGLISH)
    assert {kit.name for kit in kits} == {"patch_banana", "patch_boss", "patch_missing", "stockh2021_teampatch_faze_gold"}


def test_search_patches_is_multi_term_and_filtered():
    kits = pt.patch_kits(PATCH_ITEMS_GAME, PATCH_ENGLISH, PATCH_PACKAGE_PATHS)
    assert [kit.name for kit in pt.search_patches(kits, "crazy")] == ["patch_banana"]
    assert [kit.name for kit in pt.search_patches(kits, "patch pack")] == ["patch_boss", "patch_banana"]
    assert pt.search_patches(kits, "", rarity="legendary")[0].name == "patch_boss"
    assert [kit.name for kit in pt.search_patches(kits, "", collection="stockholm")] == [
        "stockh2021_teampatch_faze_gold"
    ]
    assert len(pt.search_patches(kits, "", limit=1)) == 1


class Converter:
    def __init__(self, items_game: str, english: str):
        self.items_game = items_game
        self.english = english
        self.reads = 0

    def read_text(self, package: Path, path: str, work_dir: Path) -> str:
        self.reads += 1
        return self.items_game if path.endswith("items_game.txt") else self.english

    def list_package(self, package: Path) -> list:
        from core.converter import PackageEntry

        return [PackageEntry("patches/case01/patch_banana.vmat_c", 4783)]


class BrokenConverter:
    def read_text(self, package: Path, path: str, work_dir: Path) -> str:
        raise AssertionError("the cache should have been used")

    def list_package(self, package: Path) -> list:
        raise AssertionError("the cache should have been used")


ITEMS_TEXT = """\
"items_game"
{
    "sticker_kits"
    {
        "4550"
        {
            "name" "patch_banana"
            "item_name" "#PatchKit_patch_banana"
            "patch_material" "case01/patch_banana"
            "item_rarity" "mythical"
        }
    }
}
"""

ENGLISH_TEXT = """\
"lang"
{
    "Tokens"
    {
        "PatchKit_patch_banana" "Crazy Banana"
    }
}
"""


def test_load_or_build_catalogue_caches(tmp_path: Path):
    cache = tmp_path / "patches.json"
    converter = Converter(ITEMS_TEXT, ENGLISH_TEXT)
    kits = pt.load_or_build_catalogue(converter, Path("pak01_dir.vpk"), cache)
    assert converter.reads == 2
    assert [kit.name for kit in kits] == ["patch_banana"]
    assert kits[0].label == "Crazy Banana"
    stored = json.loads(cache.read_text(encoding="utf-8"))
    assert stored["version"] == pt.CATALOGUE_VERSION
    assert not cache.read_bytes().startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in cache.read_bytes()

    cached = pt.load_or_build_catalogue(BrokenConverter(), Path("pak01_dir.vpk"), cache)
    assert cached[0].label == "Crazy Banana"


def test_parse_patch_slots_reads_the_outfits_own_slots():
    slots = pt.parse_patch_slots(BODY_VMAT)
    assert slots is not None
    assert slots.indices() == [0, 1]
    slot = slots.get(0)
    assert slot.usable
    assert slot.offset == (-0.162, 0.2574)
    assert slot.scale == 10.101498
    assert slot.rotation == 0.0
    assert slot.squash == 0.895
    assert slot.backing_scale == 1.239978
    assert slot.color.endswith("patch_teamstitch_ct_psd_242a5ddb.vtex")
    assert slot.backing.endswith("patch_backing_default_psd_1a8dc6eb.vtex")
    assert slots.get(2) is None
    assert slots.get(1).squash == 1.2


def test_parse_patch_slots_needs_the_shader_flag():
    assert pt.parse_patch_slots({"g_flPatch0Scale": 10.0}) is None
    assert pt.parse_patch_slots({"F_PATCHES": 0, "g_flPatch0Scale": 10.0}) is None
    assert pt.parse_patch_slots({"F_PATCHES": 1, "g_flPatch0Scale": 0.0}) is None


def test_parse_patch_textures():
    textures = pt.parse_patch_textures(PATCH_VMAT)
    assert textures.color.endswith("patch_banana_psd_4b95f6fb.vtex")
    assert textures.backing.endswith("patch_backing_default_psd_1a8dc6eb.vtex")
    assert textures.normal.endswith("patch_inspect_normal_psd_983186e4.vtex")
    assert textures.ambient_occlusion.endswith("default_ao_tga_559f1ac6.vtex")
    assert textures.metalness.endswith("default_metal_tga_dbfb4d6e.vtex")


def test_patch_uv_puts_the_slot_centre_at_the_patch_centre():
    slot = pt.PatchSlot(index=0, offset=(-0.162, 0.2574), scale=10.1, rotation=0.0)
    u, v = pt.patch_uv((0.5 + slot.offset[0], 0.5 + slot.offset[1]), slot)
    assert abs(u - 0.5) < 1e-9
    assert abs(v - 0.5) < 1e-9


def test_patch_uv_scales_and_rotates():
    slot = pt.PatchSlot(index=0, offset=(0.0, 0.0), scale=10.0, rotation=0.0)
    u, v = pt.patch_uv((0.55, 0.5), slot)
    assert abs(u - 1.0) < 1e-9 and abs(v - 0.5) < 1e-9
    assert pt.slot_bounds((0.55, 0.5), slot)
    assert not pt.slot_bounds((0.60, 0.5), slot)

    quarter = pt.PatchSlot(index=0, offset=(0.0, 0.0), scale=10.0, rotation=math.pi / 2)
    u, v = pt.patch_uv((0.55, 0.5), quarter)
    assert abs(u - 0.5) < 1e-9 and abs(v - 1.0) < 1e-9


def test_patch_uv_squash_makes_the_slot_taller():
    wide = pt.PatchSlot(index=0, offset=(0.0, 0.0), scale=10.0, squash=2.0)
    assert pt.slot_bounds((0.5, 0.549), wide)
    assert not pt.slot_bounds((0.5, 0.601), wide)
    assert pt.slot_bounds((0.549, 0.5), wide)


def test_slot_refs_and_keys():
    materials = {
        "characters/models/ctm_fbi/materials/ctm_fbi_v2_body_variantf.vmat": pt.parse_patch_slots(BODY_VMAT),
        "characters/models/ctm_sas/materials/ctm_sas_body_variantf.vmat": pt.PatchSlots({}),
    }
    refs = pt.slot_refs(materials)
    assert [(ref.material.rsplit("/", 1)[-1], ref.slot) for ref in refs] == [
        ("ctm_fbi_v2_body_variantf.vmat", 0),
        ("ctm_fbi_v2_body_variantf.vmat", 1),
    ]
    key = refs[0].key
    assert pt.split_slot_key(key) == (refs[0].material, 0)
    assert pt.split_slot_key("nonsense") == ("", -1)
    assert refs[0].label == "Slot 1"


def test_applied_patches_roundtrip():
    items = [
        pt.AppliedPatch(slot=1, name="patch_boss", label="Boss", material="outfit_a.vmat"),
        pt.AppliedPatch(slot=0, name="patch_banana", label="Crazy Banana", material="outfit_a.vmat"),
    ]
    raw = pt.serialize_applied(items)
    again = pt.deserialize_applied(raw)
    assert again == sorted(items, key=lambda item: (item.material, item.slot))
    assert pt.deserialize_applied("") == []
    assert pt.deserialize_applied("not json") == []
    assert pt.deserialize_applied('[{"slot": 9, "name": "x"}]') == []
    assert pt.deserialize_applied('[{"slot": 0}]') == []
