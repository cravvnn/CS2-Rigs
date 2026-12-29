"""Reproducible performance, memory, and fidelity benchmark harness for CS2 Rigs.

Pure-Python / NumPy mode:
    .venv/Scripts/python.exe tools/perf_bench.py --out baseline.json [--golden-dir golden]

Comparison mode (verifies bit/byte fidelity against saved golden arrays):
    .venv/Scripts/python.exe tools/perf_bench.py --out after.json --compare baseline.json --golden-dir golden

Headless Blender UI / scene mode:
    blender --background --factory-startup --python tools/perf_bench.py -- --blender --out blender_bench.json
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import struct
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "cs2_rigs") not in sys.path:
    sys.path.insert(0, str(ROOT / "cs2_rigs"))

from core import download as _download

DEFAULT_VPK = Path(r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\csgo\pak01_dir.vpk")
DEFAULT_CLI = Path.home() / "AppData/Local/cs2-rigs/tools" / f"source2viewer-{_download.CLI_VERSION}" / "Source2Viewer-CLI.exe"


def _measure(fn):
    gc.collect()
    tracemalloc.start()
    c0 = time.process_time()
    t0 = time.perf_counter()
    value = fn()
    t1 = time.perf_counter()
    c1 = time.process_time()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return value, {
        "wall_ms": round((t1 - t0) * 1000.0, 2),
        "cpu_ms": round((c1 - c0) * 1000.0, 2),
        "peak_mb": round(peak / 1e6, 2),
    }


def _make_weapon_textures(size: int, seed: int = 42):
    import numpy as np

    rng = np.random.default_rng(seed)
    small = min(1024, size)
    # Quantise inputs to 8-bit grid (realistic decoded PNG inputs)
    def u8f(shape):
        return (rng.integers(0, 256, size=shape, dtype=np.uint8).astype(np.float32)) / np.float32(255.0)

    return {
        "g_tColor": u8f((size, size, 3)),
        "g_tMetalness": u8f((size, size, 2)),
        "g_tAmbientOcclusion": u8f((size, size, 4)),
        "g_tMasks": u8f((size, size, 3)),
        "g_tPosition": u8f((size, size, 3)),
        "g_tSurface": u8f((size, size, 3)),
        "g_tNormal": u8f((small, small, 3)),
        "g_tWear": u8f((small, small, 4)),
        "g_tGrunge": u8f((small, small, 4)),
        "g_tPattern": u8f((small, small, 4)),
        "g_tOverlay": u8f((small, small, 4)),
        "g_tOverlayMask": u8f((small, small, 1)),
        "g_tCaseHardeningColorRamp": u8f((64, 64, 4)),
        "g_tPatinaAgeColorRamp": u8f((64, 64, 4)),
        "g_tPatinaAgeMask": u8f((small, small, 1)),
        "g_tPaintRoughness": u8f((small, small, 1)),
        "g_tPaintMetalness": u8f((small, small, 1)),
    }


def _make_glove_gen1_textures(size: int, seed: int = 101):
    import numpy as np

    rng = np.random.default_rng(seed)
    mid = min(1024, size)
    small = min(512, size)

    def u8f(shape):
        return (rng.integers(0, 256, size=shape, dtype=np.uint8).astype(np.float32)) / np.float32(255.0)

    tex = {
        "g_tLayerMask": u8f((mid, mid, 4)),
        "g_tSurface": u8f((mid, mid, 4)),
        "g_tNoise": u8f((small, small, 4)),
        "g_tNormal": u8f((mid, mid, 3)),
        "g_tPattern": u8f((mid, mid, 4)),
    }
    for i in range(1, 5):
        tex[f"g_tDetail{i}"] = u8f((small, small, 4))
        tex[f"g_tGrunge{i}"] = u8f((small, small, 4))
        tex[f"g_tDetailNormal{i}"] = u8f((small, small, 3))
        tex[f"g_tDamageNormal{i}"] = u8f((small, small, 3))
    return tex


def _make_glove_gen2_textures(size: int, seed: int = 202):
    import numpy as np

    rng = np.random.default_rng(seed)
    mid = min(1024, size)
    small = min(512, size)

    def u8f(shape):
        return (rng.integers(0, 256, size=shape, dtype=np.uint8).astype(np.float32)) / np.float32(255.0)

    tex = {
        "g_tLayerId": u8f((mid, mid, 4)),
        "g_tTintId": u8f((mid, mid, 4)),
        "g_tObjectProperties": u8f((mid, mid, 4)),
        "g_tNormal": u8f((mid, mid, 3)),
        "g_tPattern": u8f((mid, mid, 4)),
    }
    for i in range(1, 5):
        for kind in (
            "Surface",
            "SurfaceNormal",
            "SurfaceProperties",
            "Substrate",
            "SubstrateNormal",
            "SubstrateProperties",
            "Damage",
            "Grime",
        ):
            tex[f"g_t{kind}{i}"] = u8f((small, small, 4))
    return tex


def _make_synthetic_glb(bones: int = 80, frames: int = 90) -> tuple[bytes, bytes]:
    """Build synthetic rig + clip GLB bytes in memory for reproducible graft benchmarks."""
    import numpy as np
    from core import glb

    rng = np.random.default_rng(7)
    nodes = [{"name": f"bone_{i}", "translation": [0.0, float(i) * 0.05, 0.0]} for i in range(bones)]
    for i in range(bones - 1):
        nodes[i]["children"] = [i + 1]
    rig_doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": nodes,
        "skins": [{"joints": list(range(bones))}],
        "accessors": [],
        "bufferViews": [],
        "buffers": [{"byteLength": 0}],
    }
    times = np.linspace(0.0, 3.0, frames, dtype="<f4")
    bin_buf = bytearray()
    views = []
    accessors = []
    samplers = []
    channels = []

    def add_arr(arr: np.ndarray, typ: str):
        raw = np.ascontiguousarray(arr, dtype="<f4").tobytes()
        off = len(bin_buf)
        bin_buf.extend(raw)
        views.append({"buffer": 0, "byteOffset": off, "byteLength": len(raw)})
        acc = {"bufferView": len(views) - 1, "componentType": 5126, "count": len(arr), "type": typ}
        accessors.append(acc)
        return len(accessors) - 1

    t_acc = add_arr(times, "SCALAR")
    for i in range(bones):
        quats = rng.normal(size=(frames, 4)).astype("<f4")
        quats /= np.linalg.norm(quats, axis=-1, keepdims=True)
        # Flip random signs to exercise continuous_rotations
        flips = rng.choice(np.array([-1.0, 1.0], dtype="<f4"), size=(frames, 1))
        quats *= flips
        q_acc = add_arr(quats, "VEC4")
        samplers.append({"input": t_acc, "output": q_acc, "interpolation": "LINEAR"})
        channels.append({"sampler": len(samplers) - 1, "target": {"node": i, "path": "rotation"}})

        trans = rng.random((frames, 3), dtype="<f4")
        tr_acc = add_arr(trans, "VEC3")
        samplers.append({"input": t_acc, "output": tr_acc, "interpolation": "LINEAR"})
        channels.append({"sampler": len(samplers) - 1, "target": {"node": i, "path": "translation"}})

    clip_doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": nodes,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(bin_buf)}],
        "animations": [{"name": "bench_clip", "channels": channels, "samplers": samplers}],
    }
    with tempfile.TemporaryDirectory() as td:
        p1, p2 = Path(td) / "rig.glb", Path(td) / "clip.glb"
        glb.write_glb(p1, rig_doc, b"")
        glb.write_glb(p2, clip_doc, bytes(bin_buf))
        return p1.read_bytes(), p2.read_bytes()


def _check_or_save_golden(golden_dir: Path | None, name: str, arrays: dict, save: bool) -> dict:
    import numpy as np
    from core import png

    info = {}
    if golden_dir is None:
        return info
    golden_dir.mkdir(parents=True, exist_ok=True)
    path = golden_dir / f"{name}.npz"
    packed = {k: png.to_bytes(v) for k, v in arrays.items()}
    if save or not path.is_file():
        np.savez_compressed(path, **packed)
        info["golden"] = "saved"
        return info
    ref = np.load(path)
    max_diff = 0
    changed_frac = 0.0
    for k, arr in packed.items():
        if k not in ref:
            continue
        diff = np.abs(arr.astype(np.int16) - ref[k].astype(np.int16))
        md = int(diff.max())
        cf = float((diff > 0).mean())
        if md > max_diff:
            max_diff = md
        if cf > changed_frac:
            changed_frac = cf
    info["max_byte_diff"] = max_diff
    info["diff_pixel_frac"] = round(changed_frac, 6)
    return info


def run_core_benchmarks(golden_dir: Path | None = None, save_golden: bool = False) -> dict:
    import numpy as np
    from core import composite, finish, glb, gloves, hdri, mapcrop, png, props, skins

    results: dict[str, dict] = {}

    # 1. Golden fidelity matrix at 256x256 across all 9 weapon styles + special passes + both glove gens
    tex256 = _make_weapon_textures(256, seed=42)
    fidelity_cases = [
        ("weapon_solid", composite.SOLID, {"F_CASE_HARDENING": 1, "g_vCaseHardening": (0.5, 0.5, 0.5, 0.0)}),
        ("weapon_hydro", composite.HYDROGRAPHIC, {"F_OVERLAY_TEXTURE": 1, "F_OVERLAY_BLEND_MODE": 2}),
        ("weapon_spray_ht", composite.SPRAY, {"F_SPRAYPAINT_HALFTONE": 1, "F_USE_ALL_MASKS": 1}),
        ("weapon_anodized", composite.ANODIZED, {}),
        ("weapon_anodized_multi", composite.ANODIZED_MULTI, {"F_OVERLAY_TEXTURE": 1}),
        ("weapon_anodized_air", composite.ANODIZED_AIR, {}),
        ("weapon_custom", composite.CUSTOM, {"F_OVERLAY_TEXTURE": 1, "F_OVERLAY_BLEND_MODE": 3}),
        ("weapon_antiqued_patina", composite.ANTIQUED, {"F_PATINA_AGE": 1}),
        ("weapon_gunsmith_ch", composite.GUNSMITH, {"F_CASE_HARDENING": 1, "F_CASE_HARDENING_TRILINEAR": 1}),
    ]
    fidelity_summary = {}
    for cname, style, params in fidelity_cases:
        out = composite.compose(style, params, tex256, 256, wear=0.35, separate_inputs=True)
        fidelity_summary[cname] = _check_or_save_golden(golden_dir, cname, out, save_golden)
    g1_256 = gloves.compose({"F_PATTERN": 1, "F_CLOTH_SHADING": 1}, _make_glove_gen1_textures(256), 256, wear=0.35)
    fidelity_summary["glove_gen1"] = _check_or_save_golden(golden_dir, "glove_gen1", g1_256, save_golden)
    g2_256 = gloves.compose(
        {"g_tLayerId": "x", "F_PATTERN": 1, "F_TINT_ID": 1, "F_CLOTH_SHADING": 1},
        _make_glove_gen2_textures(256),
        256,
        wear=0.35,
    )
    fidelity_summary["glove_gen2"] = _check_or_save_golden(golden_dir, "glove_gen2", g2_256, save_golden)
    results["fidelity_256"] = fidelity_summary
    del tex256, g1_256, g2_256

    # 2. Full 2048x2048 compositor benchmarks
    tex2k = _make_weapon_textures(2048, seed=42)
    res_gun, m = _measure(lambda: composite.compose(composite.GUNSMITH, {}, tex2k, 2048, wear=0.25, separate_inputs=True))
    results["composite_gunsmith_2048"] = m
    res_ht, m = _measure(
        lambda: composite.compose(
            composite.SPRAY, {"F_SPRAYPAINT_HALFTONE": 1}, tex2k, 2048, wear=0.25, separate_inputs=True
        )
    )
    results["composite_spray_halftone_2048"] = m
    del res_ht

    # 3. PNG encode 2048x2048x3
    encoded, m = _measure(lambda: png.encode(res_gun["colour"]))
    m["bytes"] = len(encoded)
    results["png_encode_2048_rgb"] = m
    del res_gun, encoded, tex2k

    # 4. Gloves 2048x2048 Gen 1 & Gen 2
    g1_tex = _make_glove_gen1_textures(2048)
    g1_out, m = _measure(lambda: gloves.compose({"F_PATTERN": 1, "F_CLOTH_SHADING": 1}, g1_tex, 2048, wear=0.35))
    results["gloves_gen1_2048"] = m
    del g1_out, g1_tex

    g2_tex = _make_glove_gen2_textures(2048)
    g2_out, m = _measure(
        lambda: gloves.compose(
            {"g_tLayerId": "x", "F_PATTERN": 1, "F_TINT_ID": 1, "F_CLOTH_SHADING": 1}, g2_tex, 2048, wear=0.35
        )
    )
    results["gloves_gen2_2048"] = m
    del g2_out, g2_tex

    # 5. C4 LED pixels
    led_px, m = _measure(lambda: [props.c4_led_pixels("7355608") for _ in range(10)])
    m["wall_ms"] = round(m["wall_ms"] / 10.0, 3)
    m["cpu_ms"] = round(m["cpu_ms"] / 10.0, 3)
    m["sha256"] = hashlib.sha256(np.asarray(led_px[0], dtype=np.float32).tobytes()).hexdigest()[:16]
    results["c4_led_pixels"] = m

    # 6. Mapcrop 3600 AABB sphere checks
    boxes = [mapcrop.AABB((i * 0.1, i * 0.1, 0.0), (i * 0.1 + 2.0, i * 0.1 + 2.0, 3.0)) for i in range(3600)]

    def _run_crop():
        out = 0
        for _ in range(50):
            out = sum(1 for b in boxes if mapcrop.aabb_intersects_sphere(b, (50.0, 50.0, 1.0), 25.0))
        return out

    hits, m = _measure(_run_crop)
    m["wall_ms"] = round(m["wall_ms"] / 50.0, 3)
    m["hits"] = hits
    results["mapcrop_sphere_3600"] = m

    # 7. Gloves cuff_profile_fit
    ang = np.linspace(-np.pi, np.pi, 400, endpoint=False)
    arm_pts = np.column_stack((np.full_like(ang, 0.92), 0.032 * np.cos(ang), 0.025 * np.sin(ang)))
    cuff_pts = np.column_stack((np.full_like(ang, 0.94), 0.048 * np.cos(ang), 0.042 * np.sin(ang)))
    fit_out, m = _measure(lambda: [gloves.cuff_profile_fit(arm_pts, cuff_pts) for _ in range(10)])
    m["wall_ms"] = round(m["wall_ms"] / 10.0, 3)
    m["scale"] = fit_out[0].scale if fit_out[0] else None
    results["gloves_cuff_profile_fit"] = m

    # 8. GLB graft_animation (80 bones x 90 frames)
    rig_bytes, clip_bytes = _make_synthetic_glb(80, 90)
    with tempfile.TemporaryDirectory() as td:
        p_rig, p_clip, p_out = Path(td) / "r.glb", Path(td) / "c.glb", Path(td) / "o.glb"
        p_rig.write_bytes(rig_bytes)
        p_clip.write_bytes(clip_bytes)
        ch, m = _measure(lambda: glb.graft_animation(p_rig, p_clip, p_out, "bench"))
        m["channels"] = ch
        m["out_bytes"] = p_out.stat().st_size
        results["glb_graft_80x90"] = m

    # 9. HDRI exr_size on a 32 MB synthetic EXR
    with tempfile.TemporaryDirectory() as td:
        exr_path = Path(td) / "big.exr"
        hdr = (
            struct.pack("<II", hdri.EXR_MAGIC, 2)
            + b"dataWindow\x00box2i\x00"
            + struct.pack("<i4i", 16, 0, 0, 4095, 2047)
            + b"\x00"
        )
        exr_path.write_bytes(hdr + b"\x00" * (32 * 1024 * 1024))
        dims, m = _measure(lambda: hdri.exr_size(exr_path))
        m["dims"] = list(dims) if dims else None
        results["hdri_exr_size_32mb"] = m

    # 10. Real VPK + KeyValues parsing (items_game.txt + csgo_english.txt) if CS2 is installed
    if DEFAULT_VPK.is_file():
        from core.converter import Converter

        # Read items_game.txt & csgo_english.txt once using minimal VPK reader for parser benchmark
        data = DEFAULT_VPK.read_bytes()
        sig, ver, tree_size = struct.unpack_from("<III", data, 0)
        hdr_sz = 28 if ver == 2 else 12
        pos, end = hdr_sz, hdr_sz + tree_size
        locs = {}
        while pos < end:
            z = data.index(b"\x00", pos)
            ext = data[pos:z].decode("ascii", "replace")
            pos = z + 1
            if not ext:
                break
            while True:
                z = data.index(b"\x00", pos)
                folder = data[pos:z].decode("ascii", "replace")
                pos = z + 1
                if not folder:
                    break
                while True:
                    z = data.index(b"\x00", pos)
                    name = data[pos:z].decode("ascii", "replace")
                    pos = z + 1
                    if not name:
                        break
                    crc, preload, arch, off, elen, _ = struct.unpack_from("<IHHIIH", data, pos)
                    pos += 18 + preload
                    if ext == "txt" and name in ("items_game", "csgo_english"):
                        locs[name] = (arch, off, elen)

        if "items_game" in locs:
            arch, off, elen = locs["items_game"]
            with open(DEFAULT_VPK.with_name(f"pak01_{arch:03d}.vpk"), "rb") as f:
                f.seek(off)
                items_text = f.read(elen).decode("utf-8-sig", "replace")
            parsed_items, m = _measure(lambda: skins.parse_keyvalues(items_text))
            m["top_keys"] = len(parsed_items.get("items_game", {}))
            results["kv_parse_items_game"] = m
            del parsed_items, items_text

        if "csgo_english" in locs:
            arch, off, elen = locs["csgo_english"]
            with open(DEFAULT_VPK.with_name(f"pak01_{arch:03d}.vpk"), "rb") as f:
                f.seek(off)
                eng_text = f.read(elen).decode("utf-8-sig", "replace")
            parsed_eng, m = _measure(lambda: skins.parse_localisation(eng_text))
            m["tokens"] = len(parsed_eng)
            results["kv_parse_english"] = m
            del parsed_eng, eng_text

        if DEFAULT_CLI.is_file():
            conv = Converter(DEFAULT_CLI)
            entries, m = _measure(lambda: conv.list_package(DEFAULT_VPK))
            m["entries"] = len(entries)
            results["converter_list_package"] = m
            del entries

            dump_text = conv.dump_folder(DEFAULT_VPK, "weapons/paints/", "vcompmat_c")
            parsed_kv3, m = _measure(lambda: finish.split_dump(dump_text))
            m["files"] = len(parsed_kv3)
            results["kv3_split_dump_paints"] = m
            del parsed_kv3, dump_text

    return results


def _print_comparison(before: dict, after: dict) -> None:
    print(f"\n{'Benchmark':<32} {'Before ms':>10} {'After ms':>10} {'Speedup':>9} {'Before MB':>10} {'After MB':>10} {'RAM %':>8}")
    print("-" * 95)
    for k, a in after.items():
        if k == "fidelity_256" or k not in before:
            continue
        b = before[k]
        bms, ams = float(b.get("wall_ms", 0)), float(a.get("wall_ms", 0))
        bmb, amb = float(b.get("peak_mb", 0)), float(a.get("peak_mb", 0))
        spd = f"{bms / ams:.1f}x" if ams > 0 else "inf"
        ram_pct = f"{(amb / bmb) * 100:.1f}%" if bmb > 0 else "-"
        print(f"{k:<32} {bms:10.2f} {ams:10.2f} {spd:>9} {bmb:10.2f} {amb:10.2f} {ram_pct:>8}")
    if "fidelity_256" in after:
        print("\nFidelity (256x256 8-bit PNG byte diff vs baseline):")
        for cname, info in after["fidelity_256"].items():
            print(f"  {cname:<24} {info}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--compare", type=Path, default=None)
    parser.add_argument("--golden-dir", type=Path, default=None)
    parser.add_argument("--save-golden", action="store_true")
    args = parser.parse_args(argv)

    data = run_core_benchmarks(golden_dir=args.golden_dir, save_golden=args.save_golden)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    if args.compare is not None and args.compare.is_file():
        before = json.loads(args.compare.read_text(encoding="utf-8"))
        _print_comparison(before, data)
    else:
        print(json.dumps(data, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
