"""Headless Blender 5.3 E2E verification & proof render suite for Stage 1B (CS2 World Props).

Run headless:
    blender --background --factory-startup --python tools/world_props_check.py -- <out_dir>
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import prop_browser, session, world_props  # noqa: E402
from cs2_rigs.core import propbrowse as pb  # noqa: E402


def _setup_cycles(scene: bpy.types.Scene, *, samples: int = 32, res_x: int = 960, res_y: int = 540) -> None:
    scene.render.engine = "CYCLES"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.refresh_devices()
        for dev_type in ("OPTIX", "CUDA", "HIP", "METAL"):
            try:
                prefs.compute_device_type = dev_type
                prefs.refresh_devices()
                if any(d.type == dev_type for d in prefs.devices):
                    for d in prefs.devices:
                        d.use = d.type == dev_type
                    scene.cycles.device = "GPU"
                    break
            except Exception:
                continue
        else:
            scene.cycles.device = "CPU"
    except Exception:
        scene.cycles.device = "CPU"
    scene.render.resolution_x = res_x
    scene.render.resolution_y = res_y
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"


def _pick_diverse_props(items: list[pb.WorldProp]) -> list[tuple[str, pb.WorldProp]]:
    clean = [p for p in items if not p.is_technical]

    def _find(pred, fallback_pred, name: str) -> pb.WorldProp:
        for p in clean:
            if pred(p):
                return p
        for p in clean:
            if fallback_pred(p):
                return p
        raise RuntimeError(f"Could not find sample prop for {name}")

    # 1. Crate
    crate = _find(
        lambda p: p.category == "crates" and "crate" in p.key and "wooden" in p.key and p.package == "",
        lambda p: p.category == "crates" and "crate" in p.key,
        "crate",
    )
    # 2. Vehicle
    vehicle = _find(
        lambda p: p.category == "vehicles" and any(k in p.key for k in ("van", "truck", "car", "forklift")) and not any(b in p.key for b in ("wheel", "tire", "tarp", "cover", "door", "window", "mirror")) and p.package == "",
        lambda p: p.category == "vehicles" and "wheel" not in p.key,
        "vehicle",
    )
    # 3. Classic competitive map prop (Dust2 / Inferno / Mirage)
    map_prop = _find(
        lambda p: p.category in {"de_dust", "de_inferno", "de_mirage"} and any(k in p.key for k in ("vase", "pot", "bench", "barrel", "crate", "cart", "table", "chair", "fountain", "lamp")) and p.package == "",
        lambda p: p.category in {"de_dust", "de_inferno", "de_mirage"},
        "map_prop",
    )
    # 4. Pool Day map-exclusive prop
    poolday = _find(
        lambda p: p.package == "ar_pool_day.vpk" and any(k in p.key for k in ("chair", "bench", "board", "umbrella", "locker", "duck", "ring", "table", "float", "towel", "ball", "ladder")),
        lambda p: p.package == "ar_pool_day.vpk",
        "poolday",
    )
    return [
        ("crate", crate),
        ("vehicle", vehicle),
        ("map_prop", map_prop),
        ("poolday", poolday),
    ]


def _lowest_world_z(context: bpy.types.Context, root: bpy.types.Object) -> float:
    group = [root, *root.children_recursive]
    bounds = world_props._mesh_world_bounds(context, group)
    assert bounds is not None, f"No mesh bounds for {root.name}"
    return float(bounds[0].z)


def _render_mini_scene(scene: bpy.types.Scene, roots: list[bpy.types.Object], out_png: Path) -> None:
    """Render all 4 imported CS2 world props together in Cycles on a matte studio floor."""
    world = bpy.data.worlds.new("PropScene_World")
    if bpy.app.version < (5, 0, 0):
        world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg is not None:
        bg.inputs["Color"].default_value = (0.04, 0.045, 0.055, 1.0)
        bg.inputs["Strength"].default_value = 0.6
    scene.world = world

    bpy.ops.mesh.primitive_plane_add(size=40.0, location=(0.0, 0.0, 0.0))
    floor = bpy.context.active_object
    floor.name = "PropScene_Floor"
    mat = bpy.data.materials.new("PropScene_FloorMat")
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (0.09, 0.095, 0.11, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.55
    floor.data.materials.append(mat)

    # Compute combined bounds across all 4 props to frame camera cleanly.
    all_objs = [obj for r in roots for obj in (r, *r.children_recursive)]
    bounds = world_props._mesh_world_bounds(bpy.context, all_objs)
    assert bounds is not None
    low, high = bounds
    center = (low + high) * 0.5
    radius = max((high - low).length * 0.5, 1.0)

    # Studio 3-point lights
    for name, offset, energy, size, col in (
        ("Key", Vector((1.2, -1.4, 1.5)), 240.0 * radius * radius, radius * 1.4, (1.0, 0.96, 0.90)),
        ("Fill", Vector((-1.6, -1.0, 0.9)), 90.0 * radius * radius, radius * 2.0, (0.82, 0.90, 1.0)),
        ("Rim", Vector((0.0, 1.8, 1.4)), 140.0 * radius * radius, radius * 1.2, (0.76, 0.88, 1.0)),
    ):
        ld = bpy.data.lights.new(f"PropScene_{name}", type="AREA")
        ld.energy = energy
        ld.size = size
        ld.color = col
        lo = bpy.data.objects.new(f"PropScene_{name}", ld)
        scene.collection.objects.link(lo)
        lo.location = center + offset.normalized() * (radius * 2.8)
        lo.rotation_euler = (center - lo.location).to_track_quat("-Z", "Y").to_euler()

    cam_data = bpy.data.cameras.new("PropScene_Cam")
    cam_data.lens = 42.0
    cam_data.clip_start = 0.01
    cam_data.clip_end = 500.0
    cam = bpy.data.objects.new("PropScene_Cam", cam_data)
    scene.collection.objects.link(cam)
    cam.location = center + Vector((0.25, -1.0, 0.38)).normalized() * (radius * 2.45)
    cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam

    _setup_cycles(scene, samples=32, res_x=960, res_y=540)
    scene.render.filepath = str(out_png)
    bpy.ops.render.render(write_still=True)

    # Clean up proof-scene helpers so orphan check afterwards only sees world props.
    floor_mesh = floor.data
    for obj in list(bpy.data.objects):
        if obj.name.startswith("PropScene_"):
            bpy.data.objects.remove(obj, do_unlink=True)
    if floor_mesh is not None and floor_mesh.users == 0:
        bpy.data.meshes.remove(floor_mesh)
    for coll in (bpy.data.meshes, bpy.data.materials, bpy.data.lights, bpy.data.cameras, bpy.data.worlds):
        for db in [d for d in coll if d.name.startswith("PropScene_") and d.users == 0]:
            coll.remove(db)


def _check_thumbnail_png(path: Path) -> tuple[int, int, float, float]:
    """Load PNG in Blender, verify 320x240, pure-black corners, and non-black foreground."""
    assert path.is_file() and path.stat().st_size > 0, f"Missing thumbnail: {path}"
    img = bpy.data.images.load(str(path), check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        assert (w, h) == (320, 240), f"Expected 320x240, got {w}x{h} for {path.name}"
        px = list(img.pixels)
        # Check all 4 corners are pure black (0, 0, 0).
        corners = [
            (0, 0),
            (w - 1, 0),
            (0, h - 1),
            (w - 1, h - 1),
        ]
        max_corner = 0.0
        for cx, cy in corners:
            idx = (cy * w + cx) * 4
            max_corner = max(max_corner, px[idx], px[idx + 1], px[idx + 2])
        assert max_corner < 0.02, f"Corner not pure black ({max_corner:.3f}) in {path.name}"

        # Check foreground pixels exist (bright > 0.05).
        bright = 0
        peak = 0.0
        for i in range(0, len(px), 4):
            lum = max(px[i], px[i + 1], px[i + 2])
            if lum > peak:
                peak = lum
            if lum > 0.05:
                bright += 1
        coverage = bright / float(w * h)
        assert coverage > 0.02 and peak > 0.12, f"Thumbnail looks blank: coverage={coverage:.4f}, peak={peak:.3f} in {path.name}"
        return w, h, coverage, peak
    finally:
        bpy.data.images.remove(img)


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    out_dir = Path(argv[0]) if argv else Path(tempfile.mkdtemp(prefix="cs2rig_world_props_"))
    out_dir.mkdir(parents=True, exist_ok=True)

    cs2_rigs.register()
    sess = session.get()

    # 1. Live scan of pak01_dir.vpk + maps/*.vpk
    t0 = time.perf_counter()
    items = pb.scan_world_props(sess.install.main_package, sess.install.maps_dir)
    scan_sec = time.perf_counter() - t0
    clean = [p for p in items if not p.is_technical]
    tech = [p for p in items if p.is_technical]
    themes = [p for p in clean if p.group == "theme"]
    maps_props = [p for p in clean if p.group == "map"]
    poolday_props = [p for p in clean if p.package == "ar_pool_day.vpk"]

    print(
        f"SCAN: total={len(items)} clean={len(clean)} tech={len(tech)} "
        f"themes={len(themes)} maps={len(maps_props)} poolday={len(poolday_props)} in {scan_sec:.2f}s",
        flush=True,
    )
    assert len(clean) > 12500, f"Expected > 12,500 clean props, got {len(clean)}"
    assert len(poolday_props) > 0, "Expected ar_pool_day.vpk map-exclusive props"
    for p in items:
        low = p.model_path.lower()
        assert "/entities/" not in low and "/worldnodes/" not in low, f"Hammer chunk leaked: {p.model_path}"
        assert "/characters/" not in low and "/weapons/" not in low, f"Character/weapon leaked: {p.model_path}"

    # Verify filter + counts speed on the real full catalogue
    tree = pb.build_tree(items)
    t_f = time.perf_counter()
    _ = pb.filter_props(items, tree[0], "crate wood", show_technical=False)
    _ = pb.counts(items, tree, "crate wood", show_technical=False)
    filter_ms = (time.perf_counter() - t_f) * 1000.0
    print(f"FILTER+COUNTS (real {len(items)} items): {filter_ms:.2f} ms", flush=True)
    assert filter_ms < 50.0, f"Filter+counts too slow: {filter_ms:.2f} ms"

    # 2. Pick 4 diverse real CS2 props and import them at distinct cursor positions
    chosen = _pick_diverse_props(items)
    for tag, prop in chosen:
        print(f"CHOSEN [{tag}]: {prop.label} | cat={prop.category} | pkg={prop.package or 'pak01_dir.vpk'} | {prop.model_path}", flush=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    # Verify mode preservation during import (from EDIT_MESH mode)
    bpy.ops.mesh.primitive_cube_add(size=0.2, location=(0.0, -10.0, 0.0))
    temp_cube = bpy.context.active_object
    bpy.ops.object.mode_set(mode="EDIT")
    assert bpy.context.mode == "EDIT_MESH"
    scene.cursor.location = Vector((-4.5, 0.0, 0.0))
    root0 = world_props.import_world_prop(bpy.context, sess, chosen[0][1], at_cursor=True, snap_floor=True)
    assert bpy.context.mode == "EDIT_MESH", f"Mode not restored: {bpy.context.mode}"
    assert bpy.context.active_object == temp_cube
    bpy.ops.object.mode_set(mode="OBJECT")
    cube_mesh = temp_cube.data
    bpy.data.objects.remove(temp_cube, do_unlink=True)
    bpy.data.meshes.remove(cube_mesh)

    roots = [root0]
    positions = [
        Vector((-1.5, 0.0, 0.0)),
        Vector((2.2, 0.0, 0.0)),
        Vector((5.2, 0.0, 0.0)),
    ]
    for (tag, prop), pos in zip(chosen[1:], positions):
        scene.cursor.location = pos
        root = world_props.import_world_prop(bpy.context, sess, prop, at_cursor=True, snap_floor=True)
        roots.append(root)

    # Verify tags and floor snap < 0.002 m on all 4 props
    for (tag, _prop), root in zip(chosen, roots):
        assert world_props.is_world_prop(root), f"Missing world_prop role on {root.name}"
        low_z = _lowest_world_z(bpy.context, root)
        print(f"IMPORTED [{tag}]: {root.name} lowest_z={low_z:.5f}m", flush=True)
        assert abs(low_z) < 0.002, f"Floor snap failed for {root.name}: lowest_z={low_z:.5f}"

    # Render combined Cycles mini-scene proof image
    scene_png = out_dir / "prop_scene_cycles.png"
    _render_mini_scene(scene, roots, scene_png)
    assert scene_png.is_file() and scene_png.stat().st_size > 0
    print(f"RENDERED SCENE: {scene_png}", flush=True)

    # 3. Test Shift+D duplication + .blend save/reopen + 0-orphan removal
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    roots[0].select_set(True)
    for child in roots[0].children_recursive:
        child.select_set(True)
    bpy.context.view_layer.objects.active = roots[0]
    bpy.ops.object.duplicate()
    assert len(world_props.world_prop_roots()) == 5, f"Expected 5 prop roots after duplicate, got {len(world_props.world_prop_roots())}"

    with tempfile.TemporaryDirectory() as tmpdir:
        blend_path = Path(tmpdir) / "world_props_test.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
        bpy.ops.wm.open_mainfile(filepath=str(blend_path))

    reopened_roots = world_props.world_prop_roots()
    assert len(reopened_roots) == 5, f"Expected 5 prop roots after reopen, got {len(reopened_roots)}"

    for r in list(reopened_roots):
        assert world_props.remove_world_prop(r)

    assert len(world_props.world_prop_roots()) == 0
    assert len(bpy.data.objects) == 0, f"Leaked objects: {[o.name for o in bpy.data.objects]}"
    assert len(bpy.data.meshes) == 0, f"Leaked meshes: {[m.name for m in bpy.data.meshes]}"
    assert len(bpy.data.armatures) == 0, f"Leaked armatures: {[a.name for a in bpy.data.armatures]}"
    assert len(bpy.data.materials) == 0, f"Leaked materials: {[m.name for m in bpy.data.materials]}"
    leaked_imgs = [i.name for i in bpy.data.images if i.type != "RENDER_RESULT"]
    assert len(leaked_imgs) == 0, f"Leaked images: {leaked_imgs}"
    assert len(bpy.data.node_groups) == 0, f"Leaked node_groups: {[g.name for g in bpy.data.node_groups]}"
    assert len(bpy.data.actions) == 0, f"Leaked actions: {[a.name for a in bpy.data.actions]}"
    assert world_props.WORLD_PROP_COLLECTION not in bpy.data.collections, "Empty CS2 Props collection leaked"
    print("ORPHAN CHECK: 0 leaked objects/meshes/armatures/materials/images/node_groups/actions/collections!", flush=True)

    # 4. Run prop_preview_build.py on the 4 diverse props via headless Blender subprocess
    build_script = Path(prop_browser.__file__).with_name("prop_preview_build.py")
    job_payload = {
        "cli": str(sess.converter.cli),
        "main_package": str(sess.install.main_package),
        "maps_dir": str(sess.install.maps_dir) if sess.install.maps_dir else "",
        "cache_dir": str(sess.cache.version_dir),
        "thumb_dir": str(out_dir),
        "items": [
            {
                "model_path": prop.model_path,
                "package": prop.package,
                "thumb_name": pb.prop_thumb_name(prop.model_path),
            }
            for _tag, prop in chosen
        ],
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as jf:
        json.dump(job_payload, jf)
        job_path = Path(jf.name)
    try:
        t_thumb = time.perf_counter()
        res = subprocess.run(
            [
                bpy.app.binary_path,
                "--background",
                "--factory-startup",
                "--python",
                str(build_script),
                "--",
                str(job_path),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        thumb_sec = time.perf_counter() - t_thumb
        if res.returncode != 0:
            raise RuntimeError(f"prop_preview_build failed ({res.returncode}):\n{res.stdout}\n{res.stderr}")
        print(f"THUMBNAIL WORKER: 4 props rendered in {thumb_sec:.2f}s", flush=True)
    finally:
        job_path.unlink(missing_ok=True)

    for idx, (tag, prop) in enumerate(chosen, start=1):
        tname = pb.prop_thumb_name(prop.model_path)
        src_png = out_dir / tname
        w, h, cov, peak = _check_thumbnail_png(src_png)
        friendly = out_dir / f"thumb_{idx}_{tag}.png"
        shutil.copy2(src_png, friendly)
        print(f"THUMB [{tag}]: {friendly.name} ({w}x{h}, coverage={cov:.1%}, peak={peak:.2f})", flush=True)

    # 5. Exercise PropBrowser state, filtering, category switching, and clean teardown
    browser = prop_browser.PropBrowser(items=items, thumb_dir=out_dir)
    assert len(browser.visible) == len(clean)
    browser.query = "crate"
    browser.refilter()
    assert 0 < len(browser.visible) < len(clean)

    # Switch to Maps -> Pool Day
    poolday_idx = next(i for i, n in enumerate(browser.tree) if n.key == "ar_pool_day")
    browser.query = ""
    browser.node = poolday_idx
    browser.refilter()
    expected_poolday_cat = sum(1 for p in clean if p.category == "ar_pool_day")
    assert len(browser.visible) == expected_poolday_cat and expected_poolday_cat > 0

    # Toggle show_technical
    browser.node = 0
    browser.show_technical = True
    browser.refilter()
    assert len(browser.visible) == len(items)

    # Simulate loading a cached thumbnail image and verify 0 leaked preview images on cleanup
    img = bpy.data.images.load(str(out_dir / pb.prop_thumb_name(chosen[0][1].model_path)), check_existing=False)
    img[prop_browser._PREVIEW_IMG_PROP] = True
    browser._thumb_images[pb.prop_thumb_name(chosen[0][1].model_path)] = img
    browser.cleanup_thumbnails()
    prop_browser.close_browser()
    leaked_preview = [i for i in bpy.data.images if i.get(prop_browser._PREVIEW_IMG_PROP)]
    assert len(leaked_preview) == 0, f"Leaked preview images: {leaked_preview}"
    print("PROP BROWSER CHECK: PASSED (0 leaked preview images)", flush=True)

    # 6. Track A: Binary .blend Asset Cache, C-speed Append, 10x Auto-Instancing, Shift+D, Link-to-Cache & Warm Daemon
    crate_prop = chosen[0][1]
    crate_blend = world_props.prop_asset_blend_path(sess.cache.version_dir, crate_prop.model_path)
    if crate_blend.exists():
        crate_blend.unlink()

    # 6a. Cold .glb import -> auto-bakes binary .blend asset cache
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.cursor.location = Vector((0.0, 0.0, 0.0))
    t_cold = time.perf_counter()
    cold_root = world_props.import_world_prop(bpy.context, sess, crate_prop, at_cursor=True, snap_floor=True, link=False)
    cold_ms = (time.perf_counter() - t_cold) * 1000.0
    assert crate_blend.is_file() and crate_blend.stat().st_size > 0, f"Expected baked .blend cache at {crate_blend}"
    cold_low_z = _lowest_world_z(bpy.context, cold_root)
    assert abs(cold_low_z) < 0.002, f"Cold import floor snap failed: {cold_low_z}"
    print(f"TRACK-A COLD IMPORT + BAKE: {cold_ms:.1f} ms -> {crate_blend.name} ({crate_blend.stat().st_size:,} bytes)", flush=True)

    # 6b. Reset scene -> C-speed binary .blend append (< 40 ms) with exact floor-snap & packed textures
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.cursor.location = Vector((1.5, -2.0, 0.0))
    t_append = time.perf_counter()
    appended_root = world_props.import_world_prop(bpy.context, sess, crate_prop, at_cursor=True, snap_floor=True, link=False)
    append_ms = (time.perf_counter() - t_append) * 1000.0
    append_low_z = _lowest_world_z(bpy.context, appended_root)
    assert abs(append_low_z) < 0.002, f"Append floor snap failed: {append_low_z}"
    for img in bpy.data.images:
        if img.type != "RENDER_RESULT":
            assert img.packed_file is not None, f"Unpacked image in appended prop: {img.name}"
    print(f"TRACK-A BLEND APPEND: {append_ms:.1f} ms (lowest_z={append_low_z:.5f}m, all images packed)", flush=True)
    assert append_ms < 40.0, f"Binary .blend append too slow: {append_ms:.1f} ms"

    # 6c. 10x repeated crates -> automatic in-scene instancing (mesh count does NOT multiply by 10!)
    base_mesh_count = len(bpy.data.meshes)
    base_mat_count = len(bpy.data.materials)
    crate_roots = [appended_root]
    t_inst = time.perf_counter()
    for i in range(1, 10):
        scene.cursor.location = Vector((1.5 + i * 1.2, -2.0, 0.0))
        r = world_props.import_world_prop(bpy.context, sess, crate_prop, at_cursor=True, snap_floor=True, link=False)
        crate_roots.append(r)
    inst_ms = (time.perf_counter() - t_inst) * 1000.0
    assert len(bpy.data.meshes) == base_mesh_count, (
        f"Instancing failed: expected {base_mesh_count} meshes, got {len(bpy.data.meshes)}"
    )
    assert len(bpy.data.materials) == base_mat_count
    print(f"TRACK-A 9x AUTO-INSTANCING: {inst_ms:.2f} ms total ({inst_ms / 9.0:.3f} ms/prop), meshes={len(bpy.data.meshes)}", flush=True)

    # Remove 1 crate -> other 9 + shared mesh/materials stay intact
    assert world_props.remove_world_prop(crate_roots[0])
    assert len(world_props.world_prop_roots()) == 9
    assert len(bpy.data.meshes) == base_mesh_count
    assert len(bpy.data.materials) == base_mat_count

    # 6d. Shift+D duplicate of an instanced prop -> remove original -> duplicate survives -> remove all -> 0 orphans
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    crate_roots[1].select_set(True)
    for child in crate_roots[1].children_recursive:
        child.select_set(True)
    bpy.context.view_layer.objects.active = crate_roots[1]
    bpy.ops.object.duplicate()
    assert len(world_props.world_prop_roots()) == 10
    assert world_props.remove_world_prop(crate_roots[1])
    assert len(world_props.world_prop_roots()) == 9
    for r in list(world_props.world_prop_roots()):
        assert world_props.remove_world_prop(r)
    assert len(bpy.data.objects) == 0
    assert len(bpy.data.meshes) == 0
    assert len(bpy.data.materials) == 0
    assert len([i for i in bpy.data.images if i.type != "RENDER_RESULT"]) == 0
    assert len(bpy.data.node_groups) == 0
    assert len(bpy.data.libraries) == 0
    print("TRACK-A INSTANCING + SHIFT+D ORPHAN CHECK: EXACT 0 ORPHANS!", flush=True)

    # 6e. Link-to-Cache mode (link=True) -> 0 local meshes, Shift+D safe, EXACT 0 orphans including libraries/collections
    scene.cursor.location = Vector((0.0, 0.0, 0.0))
    t_link = time.perf_counter()
    linked_root = world_props.import_world_prop(bpy.context, sess, crate_prop, at_cursor=True, snap_floor=True, link=True)
    link_ms = (time.perf_counter() - t_link) * 1000.0
    assert linked_root.get(world_props.WORLD_PROP_LINKED_PROP) is True
    assert linked_root.instance_type == "COLLECTION" and linked_root.instance_collection is not None
    local_meshes = [m for m in bpy.data.meshes if m.library is None]
    assert len(local_meshes) == 0, f"Link mode created local meshes: {local_meshes}"
    assert len(bpy.data.libraries) == 1

    # Shift+D duplicate linked instance
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    linked_root.select_set(True)
    bpy.context.view_layer.objects.active = linked_root
    bpy.ops.object.duplicate()
    assert len(world_props.world_prop_roots()) == 2
    assert world_props.remove_world_prop(linked_root)
    assert len(world_props.world_prop_roots()) == 1
    assert len(bpy.data.libraries) == 1
    for r in list(world_props.world_prop_roots()):
        assert world_props.remove_world_prop(r)
    assert len(bpy.data.objects) == 0
    assert len(bpy.data.meshes) == 0
    assert len(bpy.data.materials) == 0
    assert len(bpy.data.collections) == 0, f"Leaked collections after link removal: {[c.name for c in bpy.data.collections]}"
    assert len(bpy.data.libraries) == 0, f"Leaked libraries after link removal: {[l.filepath for l in bpy.data.libraries]}"
    print(f"TRACK-A LINK-TO-CACHE ({link_ms:.1f} ms): 0 local meshes, Shift+D safe, EXACT 0 ORPHANS!", flush=True)

    # 6e2. Adversarial regressions: transformed-source instancing, snap_floor=False parity, corrupt .blend link recovery
    import math as _math
    scene.cursor.location = Vector((0.0, 0.0, 0.0))
    p_src = world_props.import_world_prop(bpy.context, sess, crate_prop, at_cursor=True, snap_floor=True)
    p_src.rotation_euler = (_math.radians(30.0), _math.radians(15.0), _math.radians(45.0))
    p_src.scale = Vector((2.5, 2.5, 2.5))
    bpy.context.view_layer.update()
    scene.cursor.location = Vector((4.0, 2.0, 0.5))
    p_clone = world_props.import_world_prop(bpy.context, sess, crate_prop, at_cursor=True, snap_floor=True)
    clone_z = _lowest_world_z(bpy.context, p_clone)
    assert abs(clone_z - 0.5) < 0.002, f"Transformed-source instancing broke floor snap: {clone_z:.5f}"
    assert max(abs(p_clone.scale[i] - 1.0) for i in range(3)) < 1e-4, f"Inherited scale: {list(p_clone.scale)}"
    assert world_props.remove_world_prop(p_src) and world_props.remove_world_prop(p_clone)

    # Corrupt non-empty .blend recovery for link=True
    blend_crate = world_props.prop_asset_blend_path(sess.cache.version_dir, crate_prop.model_path)
    blend_crate.write_bytes(b"NOT_A_VALID_BLENDER_FILE_GARBAGE")
    p_repaired = world_props.import_world_prop(bpy.context, sess, crate_prop, at_cursor=True, snap_floor=True, link=True)
    assert p_repaired.instance_collection is not None and blend_crate.stat().st_size > 1024
    assert world_props.remove_world_prop(p_repaired)
    assert len(bpy.data.libraries) == 0

    # snap_floor=False parity across cold .glb, append, auto-instance, and link=True
    door_prop = next(
        (p for p in items if "accesspanelskit01_style01_door" in p.model_path.lower()),
        chosen[1][1],
    )
    door_blend = world_props.prop_asset_blend_path(sess.cache.version_dir, door_prop.model_path)
    if door_blend.is_file():
        door_blend.unlink()
    scene.cursor.location = Vector((1.5, -1.0, 0.75))
    d_cold = world_props.import_world_prop(bpy.context, sess, door_prop, at_cursor=True, snap_floor=False)
    z_cold = _lowest_world_z(bpy.context, d_cold)
    d_inst = world_props.import_world_prop(bpy.context, sess, door_prop, at_cursor=True, snap_floor=False)
    z_inst = _lowest_world_z(bpy.context, d_inst)
    assert world_props.remove_world_prop(d_cold) and world_props.remove_world_prop(d_inst)
    d_app = world_props.import_world_prop(bpy.context, sess, door_prop, at_cursor=True, snap_floor=False)
    z_app = _lowest_world_z(bpy.context, d_app)
    assert world_props.remove_world_prop(d_app)
    d_lnk = world_props.import_world_prop(bpy.context, sess, door_prop, at_cursor=True, snap_floor=False, link=True)
    assert abs(float(d_lnk.location.z) - (0.75 + float(d_lnk.get(world_props.PROP_ASSET_ORIG_LOW_Z, 0.0)))) < 1e-4
    assert world_props.remove_world_prop(d_lnk)
    assert abs(z_inst - z_cold) < 0.002 and abs(z_app - z_cold) < 0.002, (z_cold, z_inst, z_app)
    assert len(bpy.data.objects) == 0 and len(bpy.data.libraries) == 0
    print(f"TRACK-A ADVERSARIAL REGRESSIONS OK (transform-isolated, corrupt-link repair, snap_floor=False z={z_cold:.4f}m)", flush=True)

    # 6f. Persistent Warm Daemon smoke test (multi-item batch + single-item over one JSONL session)
    daemon_props = [chosen[0][1], chosen[1][1], chosen[2][1]]
    with tempfile.TemporaryDirectory(prefix="cs2rig_daemon_test_") as dtmp:
        dtmp_path = Path(dtmp)
        d_thumb_dir = dtmp_path / "thumbs"
        d_cache_dir = dtmp_path / "cache"
        # Reuse existing GLB exports by symlinking/copying or let daemon batch-export from VPK cleanly into d_cache_dir
        cfg_path = dtmp_path / "daemon_cfg.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "cli": str(sess.converter.cli),
                    "main_package": str(sess.install.main_package),
                    "maps_dir": str(sess.install.maps_dir) if sess.install.maps_dir else "",
                    "cache_dir": str(d_cache_dir),
                    "thumb_dir": str(d_thumb_dir),
                    "idle_timeout": 60,
                }
            ),
            encoding="utf-8",
        )
        dproc = subprocess.Popen(
            [
                bpy.app.binary_path,
                "--background",
                "--factory-startup",
                "--python",
                str(build_script),
                "--",
                "--daemon",
                str(cfg_path),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        try:
            assert dproc.stdout is not None and dproc.stdin is not None
            t_start = time.perf_counter()
            got_ready = False
            for raw_line in dproc.stdout:
                line = raw_line.strip()
                if line.startswith("{"):
                    ev = json.loads(line)
                    if ev.get("event") == "ready":
                        got_ready = True
                        break
            ready_ms = (time.perf_counter() - t_start) * 1000.0
            assert got_ready, "Warm daemon never emitted ready event"

            # Send first 2 props as a multi-item batch (exercises export_models_batch sidecar texture copy!)
            batch_props = daemon_props[:2]
            t_req = time.perf_counter()
            dproc.stdin.write(
                json.dumps(
                    {
                        "cmd": "render",
                        "items": [
                            {"model_path": p.model_path, "package": p.package, "thumb_name": pb.prop_thumb_name(p.model_path)}
                            for p in batch_props
                        ],
                    }
                )
                + "\n"
            )
            dproc.stdin.flush()
            want_batch = {pb.prop_thumb_name(p.model_path) for p in batch_props}
            got_batch: set[str] = set()
            for raw_line in dproc.stdout:
                line = raw_line.strip()
                if line.startswith("{"):
                    ev = json.loads(line)
                    if ev.get("event") == "done" and ev.get("thumb_name") in want_batch:
                        assert ev.get("ok"), f"Warm daemon batch failed: {ev}"
                        got_batch.add(ev["thumb_name"])
                        if len(got_batch) >= len(want_batch):
                            break
            per_item_ms: list[float] = [(time.perf_counter() - t_req) * 1000.0]
            for prop in batch_props:
                tname = pb.prop_thumb_name(prop.model_path)
                png = d_thumb_dir / tname
                blend = world_props.prop_asset_blend_path(d_cache_dir, prop.model_path)
                glb_dir = d_cache_dir / "world_props" / pb.prop_cache_digest(prop.model_path)
                sidecars = list(glb_dir.rglob("*.png"))
                assert png.is_file() and png.stat().st_size > 0, f"Daemon missing PNG: {png}"
                assert blend.is_file() and blend.stat().st_size > 500_000, f"Batch .blend missing packed textures ({blend.stat().st_size} B): {blend}"
                assert len(sidecars) > 0, f"Batch export lost sidecar PNG textures in {glb_dir}"

            # Send 3rd prop as single-item high-priority request
            for prop in daemon_props[2:]:
                tname = pb.prop_thumb_name(prop.model_path)
                t_req = time.perf_counter()
                dproc.stdin.write(
                    json.dumps(
                        {
                            "cmd": "render",
                            "items": [{"model_path": prop.model_path, "package": prop.package, "thumb_name": tname}],
                        }
                    )
                    + "\n"
                )
                dproc.stdin.flush()
                done_ok = False
                for raw_line in dproc.stdout:
                    line = raw_line.strip()
                    if line.startswith("{"):
                        ev = json.loads(line)
                        if ev.get("event") == "done" and ev.get("thumb_name") == tname:
                            done_ok = bool(ev.get("ok"))
                            break
                dt_ms = (time.perf_counter() - t_req) * 1000.0
                per_item_ms.append(dt_ms)
                assert done_ok, f"Warm daemon failed to render {prop.model_path}"
                png = d_thumb_dir / tname
                blend = world_props.prop_asset_blend_path(d_cache_dir, prop.model_path)
                assert png.is_file() and png.stat().st_size > 0, f"Daemon missing PNG: {png}"
                assert blend.is_file() and blend.stat().st_size > 0, f"Daemon missing pre-baked .blend: {blend}"

            dproc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
            dproc.stdin.flush()
            dproc.stdin.close()
            rc = dproc.wait(timeout=15)
            assert rc == 0, f"Warm daemon exited with non-zero code: {rc}"
            print(
                f"TRACK-A WARM DAEMON: ready={ready_ms:.0f}ms, batch2+single={[round(x) for x in per_item_ms]}ms (all 3 PNGs + textured .blend caches verified, rc=0)",
                flush=True,
            )
        finally:
            for stream in (dproc.stdin, dproc.stdout):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            if dproc.poll() is None:
                dproc.kill()
                dproc.wait()

    print("WORLD PROPS E2E CHECK: ALL PASSED!", flush=True)


if __name__ == "__main__":
    main()
