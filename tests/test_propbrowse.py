"""Pure-Python unit tests for cs2_rigs.core.propbrowse."""

from __future__ import annotations

import ast
import json
import struct
import time
from pathlib import Path

from core import converter as conv_mod
from core import propbrowse as pb
from core import vpk


def _write_test_vpk(path: Path, rel_paths: list[str]) -> None:
    """Write a minimal valid VPK v2 directory file containing empty entries for `rel_paths`."""
    # Group by ext -> folder -> list of stems.
    grouped: dict[str, dict[str, list[str]]] = {}
    for rel in rel_paths:
        norm = rel.replace("\\", "/").strip("/")
        folder, sep, filename = norm.rpartition("/")
        folder_key = folder if sep else " "
        stem, dot, ext = filename.rpartition(".")
        if dot and stem:
            ext_key = ext
        else:
            stem = filename
            ext_key = " "
        grouped.setdefault(ext_key, {}).setdefault(folder_key, []).append(stem)

    tree = bytearray()
    for ext, folders in grouped.items():
        tree.extend(ext.encode("utf-8") + b"\x00")
        for folder, stems in folders.items():
            tree.extend(folder.encode("utf-8") + b"\x00")
            for stem in stems:
                tree.extend(stem.encode("utf-8") + b"\x00")
                # crc, preload_bytes, archive_index, entry_offset, entry_length, terminator
                tree.extend(struct.pack("<IHHIIH", 0, 0, vpk.VPK_INLINE_ARCHIVE, 0, 0, vpk.VPK_ENTRY_TERMINATOR))
            tree.extend(b"\x00")
        tree.extend(b"\x00")
    tree.extend(b"\x00")

    header = struct.pack("<IIIIIII", vpk.VPK_MAGIC, 2, len(tree), 0, 0, 0, 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + bytes(tree))


def test_core_propbrowse_has_zero_bpy_imports():
    for mod_obj in (pb, conv_mod):
        src = Path(mod_obj.__file__).read_text(encoding="utf-8")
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


def test_clean_prop_label():
    assert pb.clean_prop_label("models/props/wooden_crate_01.vmdl_c") == "Wooden Crate 01"
    assert pb.clean_prop_label("models/props/hr_dust_barrel_a.vmdl_c") == "Dust Barrel A"
    assert pb.clean_prop_label("models/props/prop_hvac_unit_02.vmdl") == "HVAC Unit 02"
    assert pb.clean_prop_label("models/props/office_tv_stand.vmdl_c") == "Office TV Stand"


def test_is_technical_prop():
    tech = [
        "models/props/crate_lod0.vmdl_c",
        "models/props/crate_lod2.vmdl_c",
        "models/props/barrel_gib.vmdl_c",
        "models/props/glass_broken.vmdl_c",
        "models/props/window_shatter_01.vmdl_c",
        "models/props/wall_debris_a.vmdl_c",
        "models/props/crate_destruct_01.vmdl_c",
        "models/props/truck_collision.vmdl_c",
        "models/props/car_phys.vmdl_c",
        "models/props/tree_proxy.vmdl_c",
        "models/props/stairs_clip.vmdl_c",
        "models/props/nav_blocker.vmdl_c",
        "models/props/box_temp.vmdl_c",
        "models/props/chair_test.vmdl_c",
        "models/props/lamp_placeholder.vmdl_c",
        "models/props/building_distant.vmdl_c",
        "models/props/foliage_card.vmdl_c",
        "models/props/tree_2d.vmdl_c",
        "models/props/cloud_sky.vmdl_c",
    ]
    for path in tech:
        assert pb.is_technical_prop(path), f"Expected technical: {path}"

    clean = [
        "models/props_crates/wooden_crate_01.vmdl_c",
        "models/props_vehicles/delivery_truck_01.vmdl_c",
        "models/props/de_dust/hr_dust/dust_crates/dust_crate_style_01_a.vmdl_c",
        "models/props_interiors/desk_lamp_02.vmdl_c",
        "models/props_foliage/olive_tree_01.vmdl_c",
    ]
    for path in clean:
        assert not pb.is_technical_prop(path), f"Expected clean: {path}"


def test_classify_prop_themes_and_maps():
    assert pb.classify_prop("models/props_crates/wooden_crate_01.vmdl_c")[:2] == ("theme", "crates")
    assert pb.classify_prop("models/props_vehicles/van_white.vmdl_c")[:2] == ("theme", "vehicles")
    assert pb.classify_prop("models/props_interiors/office_chair_01.vmdl_c")[:2] == ("theme", "interiors")
    assert pb.classify_prop("models/props_foliage/palm_tree_01.vmdl_c")[:2] == ("theme", "foliage")
    assert pb.classify_prop("models/props_urban/fire_hydrant_01.vmdl_c")[:2] == ("theme", "urban")
    assert pb.classify_prop("models/inventory_items/trophy_major.vmdl_c")[:2] == ("theme", "inventory")
    assert pb.classify_prop("models/props_food/coffee_mug_01.vmdl_c")[:2] == ("theme", "food")
    assert pb.classify_prop("models/props/de_dust/hr_dust/dust_arch_01.vmdl_c")[:2] == ("map", "de_dust")
    assert pb.classify_prop("models/props/de_inferno/bell_tower.vmdl_c")[:2] == ("map", "de_inferno")
    assert pb.classify_prop("models/props/de_mirage/arch_trim.vmdl_c")[:2] == ("map", "de_mirage")
    assert pb.classify_prop("models/props/custom_floatie.vmdl_c", package="ar_pool_day.vpk")[:2] == ("map", "ar_pool_day")
    assert pb.classify_prop("models/props/custom_bench.vmdl_c", package="de_thera.vpk")[:2] == ("map", "other_maps")
    assert pb.classify_prop("models/misc/unclassified_thing.vmdl_c")[:2] == ("theme", "generic")


def test_prop_thumb_name_and_digest_deterministic():
    a = pb.prop_thumb_name("models/props_crates/Wooden_Crate_01.vmdl_c")
    b = pb.prop_thumb_name("models\\props_crates\\wooden_crate_01.vmdl")
    assert a == b
    assert a.endswith(".png")
    assert len(a) == 20  # 16 hex chars + ".png"

    ba = pb.prop_blend_name("models/props_crates/Wooden_Crate_01.vmdl_c")
    bb = pb.prop_blend_name("models\\props_crates\\wooden_crate_01.vmdl")
    assert ba == bb
    assert ba == f"{pb.prop_cache_digest('models/props_crates/wooden_crate_01.vmdl_c')}_v{pb.PROP_LIB_VERSION}.blend"
    assert pb.PROP_LIB_VERSION >= 1


def test_scan_world_props_filters_exclusions_and_deduplicates(tmp_path: Path):
    main_vpk = tmp_path / "pak01_dir.vpk"
    maps_dir = tmp_path / "maps"
    pool_vpk = maps_dir / "ar_pool_day.vpk"

    _write_test_vpk(
        main_vpk,
        [
            "models/props_crates/wooden_crate_01.vmdl_c",
            "models/props_crates/wooden_crate_01_lod1.vmdl_c",
            "models/props_vehicles/van_01.vmdl_c",
            "models/props/de_dust/dust_vase_01.vmdl_c",
            # Excluded categories:
            "models/characters/ctm_sas.vmdl_c",
            "models/weapons/v_rif_ak47.vmdl_c",
            "models/player/custom_player/tm_leet.vmdl_c",
            "models/arms/v_sleeve_ct.vmdl_c",
            "models/skybox/sky_dust_clouds.vmdl_c",
            "materials/props/crate.vmat_c",
        ],
    )
    _write_test_vpk(
        pool_vpk,
        [
            # Duplicate of pak01 (must be skipped)
            "models/props_crates/wooden_crate_01.vmdl_c",
            # Map-exclusive prop (must be included under ar_pool_day)
            "models/props/pool_diving_board.vmdl_c",
            # Hammer brush / entity chunks (must be skipped!)
            "maps/ar_pool_day/entities/trigger_hurt_01.vmdl_c",
            "maps/ar_pool_day/worldnodes/node000.vmdl_c",
            "models/maps/ar_pool_day/entities/brush_01.vmdl_c",
            "models/maps/ar_pool_day/worldnodes/chunk_01.vmdl_c",
        ],
    )

    vpk.clear_cache()
    props = pb.scan_world_props(main_vpk, maps_dir)
    keys = {p.key for p in props}
    assert keys == {
        "models/props_crates/wooden_crate_01.vmdl",
        "models/props_crates/wooden_crate_01_lod1.vmdl",
        "models/props_vehicles/van_01.vmdl",
        "models/props/de_dust/dust_vase_01.vmdl",
        "models/props/pool_diving_board.vmdl",
    }
    by_key = {p.key: p for p in props}
    assert by_key["models/props_crates/wooden_crate_01.vmdl"].package == ""
    assert by_key["models/props_crates/wooden_crate_01_lod1.vmdl"].is_technical is True
    pool_prop = by_key["models/props/pool_diving_board.vmdl"]
    assert pool_prop.package == "ar_pool_day.vpk"
    assert pool_prop.group == "map"
    assert pool_prop.category == "ar_pool_day"


def test_load_or_build_catalogue_caches_and_revalidates(tmp_path: Path):
    main_vpk = tmp_path / "pak01_dir.vpk"
    cache_file = tmp_path / "world_props.json"
    _write_test_vpk(main_vpk, ["models/props_crates/crate_a.vmdl_c", "models/props_vehicles/car_b.vmdl_c"])
    vpk.clear_cache()

    items1 = pb.load_or_build_catalogue(main_vpk, None, cache_file)
    assert len(items1) == 2
    assert cache_file.is_file()
    raw = json.loads(cache_file.read_text(encoding="utf-8"))
    assert raw["version"] == pb.CATALOGUE_VERSION

    # Second load hits cache without needing main_entries callback.
    called = False

    def _fail_entries():
        nonlocal called
        called = True
        return []

    items2 = pb.load_or_build_catalogue(main_vpk, None, cache_file, main_entries=_fail_entries)
    assert not called
    assert items2 == items1

    # Stale version triggers rebuild.
    raw["version"] = 999
    cache_file.write_text(json.dumps(raw), encoding="utf-8")
    items3 = pb.load_or_build_catalogue(main_vpk, None, cache_file)
    assert len(items3) == 2
    assert json.loads(cache_file.read_text(encoding="utf-8"))["version"] == pb.CATALOGUE_VERSION


def test_filter_and_counts_speed_13500_items():
    cats = list(pb.THEME_CATEGORIES) + list(pb.MAP_CATEGORIES)
    items: list[pb.WorldProp] = []
    for idx in range(13500):
        cat = cats[idx % len(cats)]
        group = "theme" if cat in pb.THEME_CATEGORIES else "map"
        is_tech = (idx % 10) == 0
        suffix = "_lod1" if is_tech else ""
        path = f"models/props/{cat}/item_{idx:05d}{suffix}.vmdl_c"
        items.append(
            pb.WorldProp(
                key=path[:-2],
                label=f"{cat.title()} Prop {idx:05d}",
                model_path=path,
                package="ar_pool_day.vpk" if cat == "ar_pool_day" else "",
                group=group,
                category=cat,
                subcategory=cat,
                is_technical=is_tech,
            )
        )

    tree = pb.build_tree(items)
    all_node = tree[0]

    t0 = time.perf_counter()
    clean_all = pb.filter_props(items, all_node, "", show_technical=False)
    cnt_empty = pb.counts(items, tree, "", show_technical=False)
    dt_empty_ms = (time.perf_counter() - t0) * 1000.0

    assert len(clean_all) == 13500 - 1350
    assert cnt_empty[pb.ALL_NODE] == len(clean_all)
    assert cnt_empty[pb.THEMES_NODE] + cnt_empty[pb.MAPS_NODE] == cnt_empty[pb.ALL_NODE]
    assert dt_empty_ms < 50.0, f"Empty filter+counts took {dt_empty_ms:.1f} ms"

    t1 = time.perf_counter()
    q1 = pb.filter_props(items, all_node, "crates 001", show_technical=False)
    cnt_q1 = pb.counts(items, tree, "crates 001", show_technical=False)
    dt_query_ms = (time.perf_counter() - t1) * 1000.0

    assert len(q1) > 0
    assert cnt_q1[pb.ALL_NODE] == len(q1)
    assert dt_query_ms < 50.0, f"Multi-word filter+counts took {dt_query_ms:.1f} ms"

    with_tech = pb.filter_props(items, all_node, "", show_technical=True)
    assert len(with_tech) == 13500


def test_layout_and_hit_testing():
    lay = pb.compute_layout(1400, 820, scale=1.0)
    assert pb.layout(1400, 820, 1.0) == lay
    assert lay.stage.w > 100 and lay.stage.h > 100

    # Outside panel
    assert pb.hit_test(lay, 2, 2) == ("outside", -1)
    # Close button
    assert pb.hit_test(lay, lay.close.x + 5, lay.close.y + 5) == ("close", -1)
    # Search field
    assert pb.hit_test(lay, lay.search.x + 10, lay.search.y + 10) == ("search", -1)
    # Toggles (including Link Cache) & zero overlap at scales 1.0 and 1.25
    assert pb.hit_test(lay, lay.snap_toggle.x + 5, lay.snap_toggle.y + 5) == ("snap_floor", -1)
    assert pb.hit_test(lay, lay.link_toggle.x + 5, lay.link_toggle.y + 5) == ("link_cache", -1)
    assert pb.hit_test(lay, lay.tech_toggle.x + 5, lay.tech_toggle.y + 5) == ("show_technical", -1)
    for sc in (1.0, 1.25):
        ls = pb.compute_layout(1400, 820, scale=sc)
        assert ls.snap_toggle.w > 60 and ls.link_toggle.w > 60 and ls.tech_toggle.w > 60
        assert ls.snap_toggle.right < ls.link_toggle.x
        assert ls.link_toggle.right < ls.tech_toggle.x
        assert ls.tech_toggle.right <= ls.preview.right
    # Buttons
    assert pb.hit_test(lay, lay.import_cursor_btn.x + 5, lay.import_cursor_btn.y + 5) == ("import_cursor", -1)
    assert pb.hit_test(lay, lay.import_close_btn.x + 5, lay.import_close_btn.y + 5) == ("import_close", -1)
    assert pb.hit_test(lay, lay.import_cursor_btn.x + 5, lay.import_cursor_btn.y + 5, has_selection=False) == ("preview", -1)

    # Tree and list rows + scrollbar
    assert pb.hit(lay, lay.tree.x + 10, lay.tree.top - 5, tree_rows=10, list_rows=100) == ("tree", 0)
    assert pb.hit(lay, lay.list.x + 10, lay.list.top - 5, tree_rows=10, list_rows=100) == ("list", 0)
    assert pb.hit(lay, lay.list.right - 3, lay.list.top - 10, tree_rows=10, list_rows=200) == ("list_bar", -1)

    # Scroll helpers
    assert pb.thumb(lay.list, lay.row, 0.0, 2, lay.scale) is None
    bar = pb.thumb(lay.list, lay.row, 0.0, 500, lay.scale)
    assert bar is not None
    clamped = pb.clamp_scroll(-50.0, 500, lay.row, lay.list)
    assert clamped == 0.0
    scrolled = pb.scroll_to_show(0.0, 40, lay.row, lay.list)
    assert scrolled > 0.0
    restored = pb.scroll_for_thumb(lay.list, lay.row, 500, lay.scale, lay.list.top - 40.0)
    assert 0.0 < restored <= pb.max_scroll(500, lay.row, lay.list)


def test_converter_export_models_batch(tmp_path: Path):
    pkg = tmp_path / "pak01_dir.vpk"
    pkg.write_bytes(b"")
    cli = tmp_path / "Source2Viewer-CLI.exe"
    cli.write_bytes(b"")
    conv = conv_mod.Converter(cli)

    calls: list[list[str]] = []

    def fake_run(args: list[str], timeout: float) -> str:
        calls.append(list(args))
        out_idx = args.index("-o") + 1
        f_idx = args.index("-f") + 1
        out_dir = Path(args[out_idx])
        requested = [p for p in args[f_idx].split(",") if p]
        for rel in requested:
            if "broken" in rel:
                raise conv_mod.ConverterError("simulated bad model")
            target = conv_mod.exported_path(out_dir, rel, ".glb")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"glTF-dummy-" + rel.encode("utf-8"))
        return ""

    conv._run = fake_run  # type: ignore[method-assign]

    cache_root = tmp_path / "cache" / "world_props"

    def out_dir_fn(mp: str) -> Path:
        return cache_root / pb.prop_cache_digest(mp)

    # 1. Pre-cached model returns immediately with 0 CLI calls.
    p_cached = "models/props_crates/crate_cached.vmdl_c"
    cached_file = conv_mod.exported_path(out_dir_fn(p_cached), p_cached, ".glb")
    cached_file.parent.mkdir(parents=True, exist_ok=True)
    cached_file.write_bytes(b"already-cached")

    res0 = conv.export_models_batch(pkg, [p_cached], out_dir_fn)
    assert res0 == {p_cached: cached_file}
    assert len(calls) == 0

    # 2. Single missing model delegates to export() (1 CLI call).
    p1 = "models/props_crates/crate_one.vmdl_c"
    res1 = conv.export_models_batch(pkg, [p_cached, p1], out_dir_fn)
    assert p1 in res1 and res1[p1].is_file()
    assert len(calls) == 1
    assert "--gltf_export_format" in calls[0]
    assert "--gltf_export_materials" in calls[0]

    # 3. Multiple missing models run ONE multi-threaded batched CLI invocation.
    calls.clear()
    p2 = "models/props_crates/crate_two.vmdl_c"
    p3 = "models/props_crates/crate_three.vmdl_c"
    p4 = "models/props_crates/crate_four.vmdl_c"
    res_batch = conv.export_models_batch(pkg, [p2, p3, p4], out_dir_fn, materials=True, threads=4)
    assert len(calls) == 1
    assert "--threads" in calls[0] and "4" in calls[0]
    assert "--gltf_export_materials" in calls[0] and "--gltf_textures_adapt" in calls[0]
    assert set(res_batch.keys()) == {p2, p3, p4}
    for p in (p2, p3, p4):
        assert res_batch[p].is_file()

    # 4. Bad model in a batch triggers per-item fallback so healthy models still succeed.
    calls.clear()
    p_ok = "models/props_crates/crate_healthy.vmdl_c"
    p_bad = "models/props_crates/crate_broken.vmdl_c"
    res_fb = conv.export_models_batch(pkg, [p_ok, p_bad], out_dir_fn)
    assert p_ok in res_fb and res_fb[p_ok].is_file()
    assert p_bad not in res_fb
    assert len(calls) >= 2  # 1 failed batch + per-item fallbacks


def _write_minimal_glb(path: Path, uris: list[str]) -> None:
    doc = {"asset": {"version": "2.0"}, "images": [{"uri": u} for u in uris]}
    raw_json = json.dumps(doc).encode("utf-8")
    pad = (-len(raw_json)) % 4
    raw_json += b" " * pad
    total_len = 12 + 8 + len(raw_json)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    chunk = struct.pack("<I4s", len(raw_json), b"JSON")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + chunk + raw_json)


def test_export_models_batch_preserves_glb_sidecar_textures_and_heals(tmp_path: Path):
    pkg = tmp_path / "pak01_dir.vpk"
    pkg.write_bytes(b"")
    cli = tmp_path / "Source2Viewer-CLI.exe"
    cli.write_bytes(b"")
    conv = conv_mod.Converter(cli)

    calls: list[list[str]] = []

    def fake_run(args: list[str], timeout: float) -> str:
        calls.append(list(args))
        out_idx = args.index("-o") + 1
        f_idx = args.index("-f") + 1
        out_dir = Path(args[out_idx])
        for rel in [p for p in args[f_idx].split(",") if p]:
            target = conv_mod.exported_path(out_dir, rel, ".glb")
            stem = Path(rel.removesuffix("_c")).stem
            tex_name = f"{stem}_color.png"
            shared_name = "shared_detail.png"
            _write_minimal_glb(target, [tex_name, shared_name])
            (target.parent / tex_name).write_bytes(b"PNG-DATA-" + stem.encode("utf-8"))
            (target.parent / shared_name).write_bytes(b"PNG-SHARED")
        return ""

    conv._run = fake_run  # type: ignore[method-assign]
    cache_root = tmp_path / "cache" / "world_props"

    def out_dir_fn(mp: str) -> Path:
        return cache_root / pb.prop_cache_digest(mp)

    m1 = "models/props_crates/barrel_a.vmdl_c"
    m2 = "models/props_crates/barrel_b.vmdl_c"
    res = conv.export_models_batch(pkg, [m1, m2], out_dir_fn, materials=True)
    assert len(calls) == 1
    assert set(res.keys()) == {m1, m2}
    for m, stem in ((m1, "barrel_a"), (m2, "barrel_b")):
        glb = res[m]
        assert (glb.parent / f"{stem}_color.png").is_file()
        assert (glb.parent / "shared_detail.png").is_file()

    # Delete a sidecar PNG and confirm export_models_batch self-heals by re-exporting.
    (res[m1].parent / "barrel_a_color.png").unlink()
    calls.clear()
    res2 = conv.export_models_batch(pkg, [m1, m2], out_dir_fn, materials=True)
    assert len(calls) == 1
    assert (res2[m1].parent / "barrel_a_color.png").is_file()


def test_prop_thumb_name_is_unique_per_chicken_skin_material():
    base = pb.prop_thumb_name("models/chicken/chicken_silkie.vmdl_c")
    leopard = pb.prop_thumb_name(
        "models/chicken/chicken_silkie.vmdl_c",
        "materials/models/chicken/chicken_silkie_leopard.vmat_c",
    )
    leopard_alt = pb.prop_thumb_name(
        "models\\chicken\\chicken_silkie.vmdl",
        "materials\\models\\chicken\\chicken_silkie_leopard.vmat",
    )
    tiger = pb.prop_thumb_name(
        "models/chicken/chicken_silkie.vmdl_c",
        "materials/models/chicken/chicken_silkie_tiger.vmat_c",
    )
    assert leopard == leopard_alt
    assert len({base, leopard, tiger}) == 3


def test_utility_and_chickens_featured_categories_and_tree_order(tmp_path: Path):
    assert pb.CATALOGUE_VERSION == 2
    main_vpk = tmp_path / "pak01_dir.vpk"
    _write_test_vpk(
        main_vpk,
        [
            "weapons/models/c4/weapon_c4.vmdl_c",
            "weapons/models/c4/defuse_multimeter.vmdl_c",
            "weapons/models/grenade/hegrenade/weapon_hegrenade.vmdl_c",
            "weapons/models/grenade/flashbang/weapon_flashbang.vmdl_c",
            "weapons/models/grenade/smokegrenade/weapon_smokegrenade.vmdl_c",
            "weapons/models/grenade/molotov/weapon_molotov.vmdl_c",
            "weapons/models/grenade/incendiary/weapon_incendiarygrenade.vmdl_c",
            "weapons/models/grenade/decoy/weapon_decoy.vmdl_c",
            "weapons/models/defuser/defuser.vmdl_c",
            "weapons/models/taser/weapon_pist_taser.vmdl_c",
            "models/chicken/chicken.vmdl_c",
            "models/chicken/chicken_polish.vmdl_c",
            "models/chicken/chicken_silkie.vmdl_c",
            "models/chicken/chick.vmdl_c",
            "models/chicken/chicken_roasted.vmdl_c",
            "models/chicken/egg_pristine.vmdl_c",
            "models/chicken/chicknegg.vmdl_c",
            "models/props/cs_italy/dead_chicken.vmdl_c",
            "models/chicken_feed/chicken_feed.vmdl_c",
            "models/chicken_feed/chicken_feed_bag.vmdl_c",
            "materials/models/chicken/chicken_silkie_leopard.vmat_c",
            "materials/models/chicken/chicken_polish_pink.vmat_c",
            "materials/models/chicken/chicken_catalan_red_yellow_gradient.vmat_c",
            "models/props_crates/wooden_crate_01.vmdl_c",
        ],
    )
    vpk.clear_cache()

    items = pb.scan_world_props(main_vpk)
    tree = pb.build_tree(items)
    assert [n.key for n in tree[:4]] == [pb.ALL_NODE, pb.UTILITY_NODE, pb.CHICKENS_NODE, pb.THEMES_NODE]
    assert tree[1].label == "Utility & Gear"
    assert tree[2].label == "Chickens & Skins"

    cnt = pb.counts(items, tree)
    assert cnt[pb.UTILITY_NODE] == 10
    assert cnt[pb.CHICKENS_NODE] == 13  # 6 curated + 4 extra chicken props + 3 skins
    assert cnt[pb.THEMES_NODE] == 1  # wooden_crate_01 only (no duplicated chicken models)
    assert cnt[pb.ALL_NODE] == 24

    util_items = pb.filter_props(items, tree[1])
    assert len(util_items) == 10
    assert all(it.prop_kind == "utility" and it.curated_key for it in util_items)

    chicken_items = pb.filter_props(items, tree[2])
    assert len(chicken_items) == 13
    leopard = next(it for it in chicken_items if it.label == "Silkie · Leopard")
    assert leopard.curated_key == "chicken_silkie"
    assert leopard.material_path == "materials/models/chicken/chicken_silkie_leopard.vmat_c"
    assert leopard.prop_kind == "chicken"

    # Serialization round-trip preserves new optional fields cleanly.
    rt = pb.WorldProp.from_dict(leopard.to_dict())
    assert rt == leopard
    # Legacy JSON without optional fields still loads cleanly.
    legacy = pb.WorldProp.from_dict(
        {"key": "models/x.vmdl", "label": "X", "model_path": "models/x.vmdl_c", "package": "", "group": "theme", "category": "crates"}
    )
    assert legacy.prop_kind == "" and legacy.curated_key == "" and legacy.material_path == ""



