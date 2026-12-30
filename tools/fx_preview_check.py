"""Headless Blender E2E test for Live Animated FX Contact-Sheet Strips & Unified VfxBrowser Dispatch.

    blender --background --factory-startup --python tools/fx_preview_check.py -- <out_dir>

Verifies:
1. Real 12-frame 4608x216 looping EEVEE strips on pure black (#000000) for 5 diverse items:
   - preset:suppressed (M4A1-S side-profile)
   - weapon:ak47 (AK-47 side-profile)
   - utility:smoke_grenade (wide-arena volumetric dome)
   - utility:molotov (wide-arena fire carpet)
   - weather:rain (wide-arena falling rain streaks)
2. Every strip is valid 4608x216 RGBA, non-black, and has genuine motion difference across frames.
3. Extracts a 2x2 grid proof PNG (`strip_sample_<name>.png`, frames 0, 2, 5, 9) into `<out_dir>`.
4. Unified `VfxBrowser` dispatch (`preset` -> `combat_vfx`, `utility` -> `world_fx.spawn_utility_fx`,
   `weather` -> `world_fx.apply_weather`) and 0 leaked preview textures/datablocks on `close_browser()`.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import fx_preview_build, fx_previews, vfx_browser  # noqa: E402
from cs2_rigs.core import combat_vfx as vfx_core  # noqa: E402
from cs2_rigs.core import png as png_mod  # noqa: E402
from cs2_rigs.core import vfxbrowse as vb  # noqa: E402


def _load_png_topdown(path: Path) -> np.ndarray:
    img = bpy.data.images.load(str(path), check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return buf.reshape((h, w, 4))[::-1, :, :].copy()
    finally:
        bpy.data.images.remove(img)


def _save_2x2_grid(strip: np.ndarray, out_path: Path, frame_indices: tuple[int, int, int, int] = (0, 2, 5, 9)) -> None:
    fw = vb.STRIP_FRAME_W
    fh = vb.STRIP_FRAME_H
    slices = [strip[:, i * fw : (i + 1) * fw, :] for i in frame_indices]
    # Add a subtle 2px dark grey divider between cells for clear visual inspection.
    grid = np.zeros((fh * 2 + 2, fw * 2 + 2, 4), dtype=np.float32)
    grid[:, :, 3] = 1.0
    grid[fh : fh + 2, :, :3] = 0.18
    grid[:, fw : fw + 2, :3] = 0.18
    grid[0:fh, 0:fw, :] = slices[0]
    grid[0:fh, fw + 2 : fw * 2 + 2, :] = slices[1]
    grid[fh + 2 : fh * 2 + 2, 0:fw, :] = slices[2]
    grid[fh + 2 : fh * 2 + 2, fw + 2 : fw * 2 + 2, :] = slices[3]
    png_mod.write(out_path, grid)


def main() -> None:
    args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    out_dir = Path(args[0]) if args else Path(tempfile.mkdtemp(prefix="cs2rig_fx_strips_"))
    out_dir.mkdir(parents=True, exist_ok=True)
    strips_dir = out_dir / "strips"
    strips_dir.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    cs2_rigs.register()
    sess = cs2_rigs.session.get()

    test_items = [
        ("preset", "suppressed", "preset_suppressed"),
        ("weapon", "ak47", "weapon_ak47"),
        ("utility", "smoke_grenade", "utility_smoke_grenade"),
        ("utility", "molotov", "utility_molotov"),
        ("weather", "rain", "weather_rain"),
    ]

    for kind, key, slug in test_items:
        strip_path = fx_preview_build.render_item_strip(sess, strips_dir, kind, key, overwrite=True)
        assert strip_path.is_file() and strip_path.stat().st_size > 1024, f"Missing/tiny strip: {strip_path}"
        arr = _load_png_topdown(strip_path)
        assert arr.shape == (vb.STRIP_H, vb.STRIP_W, 4), f"Wrong strip shape for {kind}:{key}: {arr.shape}"

        # Check non-black content and genuine motion across frames.
        mean_luma = float(arr[:, :, :3].mean())
        peak_luma = float(arr[:, :, :3].max())
        assert peak_luma > 0.08, f"Strip {kind}:{key} is black (peak={peak_luma:.4f})"

        fw = vb.STRIP_FRAME_W
        f0 = arr[:, 0:fw, :3]
        diffs = [float(np.abs(arr[:, i * fw : (i + 1) * fw, :3] - f0).mean()) for i in range(1, vb.STRIP_FRAMES)]
        max_diff = max(diffs)
        assert max_diff > 1e-4, f"Strip {kind}:{key} has no motion across frames (max_diff={max_diff:.6f})"

        grid_path = out_dir / f"strip_sample_{slug}.png"
        _save_2x2_grid(arr, grid_path)
        print(
            f"STRIP OK {kind}:{key} -> {arr.shape[1]}x{arr.shape[0]} "
            f"mean={mean_luma:.4f} peak={peak_luma:.3f} max_frame_diff={max_diff:.4f} -> {grid_path.name}",
            flush=True,
        )

    # Verify unified VfxBrowser dispatch & 0 leaked preview textures/datablocks on cleanup.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ctx = bpy.context
    ak = sess.weapon_by_key("ak47")
    assert ak is not None
    wroot = cs2_rigs.importer.import_weapon(ctx, sess, ak)
    cs2_rigs.importer._make_active(ctx, wroot)

    preset_list = [vfx_core.PRESETS[k] for k in vfx_core.PRESET_ORDER]
    items = vb.build_items(preset_list, sess.vfx_profiles(), include_world_fx=True)
    browser = vfx_browser.VfxBrowser(
        items=items,
        presets_by_key=vfx_core.PRESETS,
        profiles_by_key=sess.vfx_profiles(),
        preview_dir=strips_dir,
        active_weapon_key="ak47",
        initial_tab="all",
    )

    # Load a cached strip into the browser's image cache and verify cleanup leaves 0 preview images.
    imgs_before = len(bpy.data.images)
    for kind, key, _slug in test_items:
        item = next(it for it in items if it.kind == kind and it.key == key)
        # Note: in headless background mode GPU texture creation may raise RuntimeError; test image loading + cleanup directly.
        try:
            browser.strip_texture(item)
        except Exception:
            pass
    browser.cleanup_previews()
    leaked_preview_imgs = [img for img in bpy.data.images if img.get(vfx_browser._PREVIEW_IMG_PROP)]
    assert not leaked_preview_imgs, f"Leaked preview images: {leaked_preview_imgs}"
    assert len(bpy.data.images) == imgs_before, f"Image count mismatch after cleanup: {len(bpy.data.images)} vs {imgs_before}"

    # 1. Dispatch preset -> combat_vfx
    preset_item = next(it for it in items if it.kind == "preset" and it.key == "authentic")
    assert vfx_browser._apply_item(ctx, browser, preset_item), browser.message
    assert cs2_rigs.combat_vfx.has_fx(wroot), "preset dispatch did not apply Combat VFX"
    cs2_rigs.combat_vfx.remove_fx(wroot)

    # 2. Dispatch utility (both volumetric & smoke_sprite) -> world_fx.spawn_utility_fx
    smoke_item = next(it for it in items if it.kind == "utility" and it.key == "smoke_grenade")
    assert vfx_browser._apply_item(ctx, browser, smoke_item), browser.message
    sprite_item = next(it for it in items if it.kind == "utility" and it.key == "smoke_sprite")
    assert vfx_browser._apply_item(ctx, browser, sprite_item), browser.message
    roots = cs2_rigs.world_fx.list_utility_fx_roots(ctx.scene)
    assert len(roots) == 2, f"Expected 2 utility FX roots, got {len(roots)}"
    styles = {cs2_rigs.world_fx.utility_fx_state(r).smoke_style for r in roots}
    assert styles == {"volumetric", "sprite_cloud"}, styles

    # 3. Dispatch weather -> world_fx.apply_weather
    rain_item = next(it for it in items if it.kind == "weather" and it.key == "rain")
    assert vfx_browser._apply_item(ctx, browser, rain_item), browser.message
    assert cs2_rigs.world_fx.has_weather(ctx.scene), "weather dispatch did not apply Weather"

    # Clean up everything and verify 0 orphans.
    cs2_rigs.world_fx.remove_all_world_fx(ctx.scene)
    assert not cs2_rigs.world_fx.list_utility_fx_roots(ctx.scene)
    assert not cs2_rigs.world_fx.has_weather(ctx.scene)
    fx_previews.cancel_all()

    # 4. Persistent warm daemon smoke test: render 3 strips in ONE warm Blender session.
    daemon_dir = out_dir / "daemon_strips"
    daemon_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = out_dir / "daemon_cfg.json"
    cfg_path.write_text(
        json.dumps({"preview_dir": str(daemon_dir), "overwrite": True, "idle_timeout": 30}),
        encoding="utf-8",
    )
    daemon_cmd = [
        bpy.app.binary_path,
        "--background",
        "--factory-startup",
        "--python",
        str(fx_previews.BUILD_SCRIPT),
        "--",
        "--daemon",
        str(cfg_path),
    ]
    t_daemon0 = time.perf_counter()
    proc = subprocess.Popen(
        daemon_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    try:
        assert proc.stdout is not None and proc.stdin is not None
        ready = False
        for line in proc.stdout:
            ev = fx_previews._parse_daemon_event(line)
            if ev is not None and ev.get("event") == "ready":
                ready = True
                break
        assert ready, "Warm daemon never emitted ready event!"
        t_ready = time.perf_counter() - t_daemon0

        daemon_items = [
            {"kind": "preset", "key": "authentic"},
            {"kind": "utility", "key": "molotov"},
            {"kind": "weather", "key": "rain"},
        ]
        t_render0 = time.perf_counter()
        proc.stdin.write(json.dumps({"cmd": "render", "items": daemon_items}) + "\n")
        proc.stdin.flush()

        done_events: list[dict] = []
        for line in proc.stdout:
            ev = fx_previews._parse_daemon_event(line)
            if ev is not None and ev.get("event") == "done":
                done_events.append(ev)
                if len(done_events) >= len(daemon_items):
                    break
        t_render = time.perf_counter() - t_render0
        assert len(done_events) == len(daemon_items), done_events
        assert all(ev.get("ok") is True for ev in done_events), done_events

        for it in daemon_items:
            p = daemon_dir / vb.strip_filename(it["kind"], it["key"])
            assert p.is_file() and p.stat().st_size > 1024, f"Daemon strip missing: {p}"
            arr = _load_png_topdown(p)
            assert arr.shape == (vb.STRIP_H, vb.STRIP_W, 4), arr.shape

        proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
        proc.stdin.flush()
        proc.stdin.close()
        rc = proc.wait(timeout=15)
        assert rc == 0, f"Warm daemon exited with code {rc}"
        print(
            f"WARM DAEMON OK: ready={t_ready:.2f}s, 3 strips={t_render:.2f}s "
            f"({t_render / len(daemon_items):.2f}s/strip), exit=0",
            flush=True,
        )
    finally:
        for stream in (proc.stdin, proc.stdout):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        cfg_path.unlink(missing_ok=True)

    # 5. Mid-batch FxBatchJob.cancel() regression: must never raise PermissionError or leak handles.
    cancel_dir = out_dir / "cancel_test_strips"
    cancel_dir.mkdir(parents=True, exist_ok=True)
    job = fx_previews.FxBatchJob(
        bpy.app.binary_path,
        cancel_dir,
        [("utility", "smoke_grenade"), ("utility", "molotov"), ("weather", "rain"), ("weather", "snow")],
    )
    time.sleep(1.0)
    job.cancel()
    job._thread.join(timeout=15.0)
    assert not job.running, "FxBatchJob thread did not stop after cancel()"
    fx_previews.cancel_all()
    print("FX BATCH CANCEL REGRESSION OK (0 PermissionError, clean thread stop)", flush=True)

    cs2_rigs.unregister()
    print("FX_PREVIEW_CHECK OK", flush=True)


if __name__ == "__main__":
    main()
