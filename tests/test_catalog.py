"""Pure-Python tests for core.steam workshop_dir and core.catalog Workshop map discovery."""

from __future__ import annotations

import ast
import struct
from pathlib import Path

from core import catalog, steam, vpk


def _write_vpk(path: Path, entries: dict[str, bytes]) -> Path:
    """Build a minimal valid VPK v2 file with inline entries."""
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
                    struct.pack(
                        "<IHHIIH",
                        0,  # crc
                        0,  # preload bytes
                        vpk.VPK_INLINE_ARCHIVE,
                        offset,
                        len(payload),
                        vpk.VPK_ENTRY_TERMINATOR,
                    )
                )
            tree.append(0)
        tree.append(0)
    tree.append(0)

    header = struct.pack("<IIIIIII", vpk.VPK_MAGIC, 2, len(tree), len(data), 0, 0, 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + bytes(tree) + bytes(data))
    return path


def test_steam_and_catalog_have_zero_blender_or_numpy_imports():
    forbidden = {"bpy", "bmesh", "mathutils", "numpy"}
    for mod in (steam, catalog):
        tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        assert imported.isdisjoint(forbidden), f"Forbidden imports in {mod.__name__}: {imported & forbidden}"


def test_game_install_workshop_dir(tmp_path):
    root = tmp_path / "steamapps" / "common" / steam.INSTALL_DIR_NAME
    install = steam.GameInstall(root)
    assert install.workshop_dir == tmp_path / "steamapps" / "workshop" / "content" / "730"


def test_gamemap_defaults_remain_backwards_compatible():
    m = catalog.GameMap("de_dust2", "maps/de_dust2.vpk")
    assert m.source == "official"
    assert m.workshop_id == ""
    assert m.world_path == "maps/de_dust2.vmap_c"


def test_workshop_maps_from_dir_direct_vwrld_and_nested_vpk(tmp_path):
    ws = tmp_path / "workshop" / "content" / "730"

    # 1. Direct .vwrld_c inside a single VPK
    _write_vpk(ws / "1001" / "1001.vpk", {"maps/de_thera/world.vwrld_c": b"world"})

    # 2. Multi-part *_dir.vpk preferred over *_000.vpk, with nested maps/*.vpk + skybox + overview
    (ws / "1002").mkdir(parents=True)
    (ws / "1002" / "1002_000.vpk").write_bytes(b"NOT_A_VPK_CHUNK")
    _write_vpk(
        ws / "1002" / "1002_dir.vpk",
        {
            "maps/snowresort_skybox_01.vpk": b"sky",
            "maps/cs_alpine.vpk": b"map",
            "resource/overviews/cs_alpine.txt": b'"cs_alpine" {}',
        },
    )

    # 3. Duplicate name across another workshop folder should be deduplicated cleanly
    _write_vpk(ws / "1003" / "1003.vpk", {"maps/de_thera/world.vwrld_c": b"dup"})

    # 4. Fallback to ws_<id> when .vwrld_c has no map folder name
    _write_vpk(ws / "1004" / "1004.vpk", {"world.vwrld_c": b"bare"})

    # 5. Non-map VPK (sound mod only) should be ignored
    _write_vpk(ws / "1005" / "1005.vpk", {"sounds/bird.vsnd_c": b"snd"})

    found = catalog.workshop_maps_from_dir(ws)
    assert [(m.name, m.workshop_id, m.source) for m in found] == [
        ("cs_alpine", "1002", "workshop"),
        ("de_thera", "1001", "workshop"),
        ("ws_1004", "1004", "workshop"),
    ]
    assert Path(found[0].package).name == "1002_dir.vpk"


def test_official_maps_in_untouched(tmp_path):
    maps_dir = tmp_path / "maps"
    maps_dir.mkdir()
    for name in ("de_dust2", "de_inferno", "de_dust2_vanity", "graphics_settings"):
        (maps_dir / f"{name}.vpk").write_bytes(b"")
    official = catalog.maps_in(maps_dir)
    assert [m.name for m in official] == ["de_dust2", "de_inferno", "de_dust2_vanity"]
    assert all(m.source == "official" and m.workshop_id == "" for m in official)


def test_viewmodel_weapon_clip_fallback_matches_action_variants():
    clips = [
        "animation/anims/world/rifle/rifle_ak/draw_ak",
        "animation/anims/world/rifle/rifle_ak/draw_crouch_ak",
        "animation/anims/world/rifle/rifle_ak/reload_crouch_ak_silent",
        "animation/anims/world/rifle/rifle_ak/shoot_ak",
        "animation/anims/world/rifle/rifle_ak/idle_ak",
        "animation/anims/world/grenade/_default_grenade/pullpin_grenade",
        "animation/anims/viewmodel/rifle/rifle_ak/draw_ak",
        "animation/anims/viewmodel/rifle/rifle_ak/reload_silent_ak",
        "animation/anims/viewmodel/rifle/rifle_ak/shoot1_ak",
        "animation/anims/viewmodel/pistol/pistol_glock18/draw_glock18",
        "animation/anims/viewmodel/grenade/_default_grenade/pullpin_grenade",
    ]
    ak = catalog.Weapon("ak47", "weapons/models/ak47/weapon_rif_ak47.vmdl_c", "rif", "AK-47")
    glock = catalog.Weapon("glock18", "weapons/models/glock18/weapon_pist_glock18.vmdl_c", "pist", "Glock-18")

    # Direct standing match (e.g. AK draw)
    assert (
        catalog.viewmodel_weapon_clip_fallback("animation/anims/world/rifle/rifle_ak/draw_ak", clips, ak)
        == "animation/anims/viewmodel/rifle/rifle_ak/draw_ak"
    )
    # Crouch stripped -> standing viewmodel match
    assert (
        catalog.viewmodel_weapon_clip_fallback("animation/anims/world/rifle/rifle_ak/draw_crouch_ak", clips, ak)
        == "animation/anims/viewmodel/rifle/rifle_ak/draw_ak"
    )
    # Silent reload reorder
    assert (
        catalog.viewmodel_weapon_clip_fallback("animation/anims/world/rifle/rifle_ak/reload_crouch_ak_silent", clips, ak)
        == "animation/anims/viewmodel/rifle/rifle_ak/reload_silent_ak"
    )
    # shoot_<wpn> -> shoot1_<wpn>
    assert (
        catalog.viewmodel_weapon_clip_fallback("animation/anims/world/rifle/rifle_ak/shoot_ak", clips, ak)
        == "animation/anims/viewmodel/rifle/rifle_ak/shoot1_ak"
    )
    # Folder alias match (pistol_glock -> pistol_glock18)
    assert (
        catalog.viewmodel_weapon_clip_fallback("animation/anims/world/pistol/pistol_glock/draw_glock", clips, glock)
        == "animation/anims/viewmodel/pistol/pistol_glock18/draw_glock18"
    )
    # Idle, default, shared, and already-viewmodel clips never match
    assert catalog.viewmodel_weapon_clip_fallback("animation/anims/world/rifle/rifle_ak/idle_ak", clips, ak) == ""
    assert catalog.viewmodel_weapon_clip_fallback("animation/anims/world/grenade/_default_grenade/pullpin_grenade", clips) == ""
    assert catalog.viewmodel_weapon_clip_fallback("animation/anims/world/shared/jump_land", clips, ak) == ""
    assert catalog.viewmodel_weapon_clip_fallback("animation/anims/viewmodel/rifle/rifle_ak/draw_ak", clips, ak) == ""


def test_weapon_track_lengths_compatible():
    assert catalog.weapon_track_lengths_compatible(31, 31)
    assert catalog.weapon_track_lengths_compatible(34, 34)
    assert catalog.weapon_track_lengths_compatible(31, 34)
    assert not catalog.weapon_track_lengths_compatible(31, 60)
    assert not catalog.weapon_track_lengths_compatible(1, 31)
    assert not catalog.weapon_track_lengths_compatible(0, 0)
