"""Unit tests for cs2_rigs.core.vpk and Converter VPK/batch fast paths (Blender-free)."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from core import converter, vpk


def _build_vpk(
    tmp_path: Path,
    files: dict[str, tuple[bytes, bytes, int]],
    *,
    version: int = 2,
    name: str = "pak01_dir.vpk",
) -> Path:
    """Build a synthetic VPK v1 or v2 archive.

    `files` maps rel_path -> (preload_bytes, body_bytes, archive_index).
    archive_index == 0x7FFF stores body_bytes inline after the directory tree;
    other indices write to `<prefix>_<idx:03d>.vpk`.
    """
    # Group by ext -> folder -> list[(stem, preload, body, archive_index)]
    tree_map: dict[str, dict[str, list[tuple[str, bytes, bytes, int]]]] = {}
    for rel_path, (preload, body, arch_idx) in files.items():
        norm = rel_path.replace("\\", "/").strip("/")
        folder, sep, filename = norm.rpartition("/")
        folder = folder if sep else " "
        stem, dot, ext = filename.rpartition(".")
        if not (dot and stem):
            stem, ext = filename, " "
        tree_map.setdefault(ext, {}).setdefault(folder, []).append((stem, preload, body, arch_idx))

    inline_data = bytearray()
    external_data: dict[int, bytearray] = {}
    tree = bytearray()

    for ext, folders in tree_map.items():
        tree.extend(ext.encode("utf-8") + b"\x00")
        for folder, items in folders.items():
            tree.extend(folder.encode("utf-8") + b"\x00")
            for stem, preload, body, arch_idx in items:
                tree.extend(stem.encode("utf-8") + b"\x00")
                if arch_idx == vpk.VPK_INLINE_ARCHIVE:
                    offset = len(inline_data)
                    inline_data.extend(body)
                else:
                    buf = external_data.setdefault(arch_idx, bytearray())
                    offset = len(buf)
                    buf.extend(body)
                tree.extend(
                    struct.pack(
                        "<IHHIIH",
                        0x12345678,
                        len(preload),
                        arch_idx,
                        offset,
                        len(body),
                        vpk.VPK_ENTRY_TERMINATOR,
                    )
                )
                tree.extend(preload)
            tree.append(0)
        tree.append(0)
    tree.append(0)

    vpk_path = tmp_path / name
    if version == 1:
        header = struct.pack("<III", vpk.VPK_MAGIC, 1, len(tree))
    else:
        header = struct.pack("<IIIIIII", vpk.VPK_MAGIC, 2, len(tree), len(inline_data), 0, 0, 0)

    vpk_path.write_bytes(header + bytes(tree) + bytes(inline_data))

    prefix = name[:-8] if name.lower().endswith("_dir.vpk") else vpk_path.stem
    for arch_idx, buf in external_data.items():
        (tmp_path / f"{prefix}_{arch_idx:03d}.vpk").write_bytes(bytes(buf))

    return vpk_path


def test_vpk_v2_list_and_read_inline_external_and_preload(tmp_path):
    vpk.clear_cache()
    pkg = _build_vpk(
        tmp_path,
        {
            "scripts/items/items_game.txt": (b"HEAD", b":body_text", 0),
            "resource/csgo_english.txt": (b"\xef\xbb\xbf", b'"lang" {}', vpk.VPK_INLINE_ARCHIVE),
            "root_file.txt": (b"", b"at root", vpk.VPK_INLINE_ARCHIVE),
            "noext": (b"", b"plain", vpk.VPK_INLINE_ARCHIVE),
            "materials/skybox/sky_dust2.vmat_c": (b"AB", b"CDEF", 1),
        },
        version=2,
    )
    assert vpk.is_vpk(pkg)

    entries = vpk.list_entries(pkg)
    by_path = {e.path: e.size for e in entries}
    assert by_path == {
        "scripts/items/items_game.txt": 14,
        "resource/csgo_english.txt": 12,
        "root_file.txt": 7,
        "noext": 5,
        "materials/skybox/sky_dust2.vmat_c": 6,
    }
    assert isinstance(entries[0], converter.PackageEntry)

    # Filtering by path prefix and extension
    skies = vpk.list_entries(pkg, path_filter="materials/skybox", extensions="vmat_c")
    assert [e.path for e in skies] == ["materials/skybox/sky_dust2.vmat_c"]

    txts = vpk.list_entries(pkg, extensions="txt")
    assert {e.path for e in txts} == {"scripts/items/items_game.txt", "resource/csgo_english.txt", "root_file.txt"}

    # Reading bytes & text (preload + archive, inline with BOM, root, no extension)
    assert vpk.read_bytes(pkg, "scripts/items/items_game.txt") == b"HEAD:body_text"
    assert vpk.read_text(pkg, "resource/csgo_english.txt") == '"lang" {}'
    assert vpk.read_text(pkg, "root_file.txt") == "at root"
    assert vpk.read_bytes(pkg, "noext") == b"plain"
    assert vpk.read_bytes(pkg, "materials/skybox/sky_dust2.vmat_c") == b"ABCDEF"
    # Case-insensitive and backslash-tolerant lookup
    assert vpk.read_bytes(pkg, r"SCRIPTS\ITEMS\ITEMS_GAME.TXT") == b"HEAD:body_text"

    with pytest.raises(FileNotFoundError):
        vpk.read_bytes(pkg, "missing/file.txt")


def test_vpk_v1_inline_and_converter_fast_path(tmp_path):
    vpk.clear_cache()
    pkg = _build_vpk(
        tmp_path,
        {"scripts/hello.txt": (b"", b"hello v1", vpk.VPK_INLINE_ARCHIVE)},
        version=1,
        name="map_v1.vpk",
    )
    assert vpk.is_vpk(pkg)
    assert vpk.read_text(pkg, "scripts/hello.txt") == "hello v1"

    # Converter uses VPK fast path without ever invoking Source2Viewer-CLI
    conv = converter.Converter(tmp_path / "nonexistent_cli.exe")
    entries = conv.list_package(pkg)
    assert entries == [converter.PackageEntry("scripts/hello.txt", 8)]
    assert conv.read_text(pkg, "scripts/hello.txt", tmp_path) == "hello v1"


def test_converter_falls_back_for_non_vpk_files(tmp_path, monkeypatch):
    fake_pkg = tmp_path / "fake.vpk"
    fake_pkg.write_bytes(b"not a vpk")
    assert not vpk.is_vpk(fake_pkg)

    conv = converter.Converter(tmp_path / "missing.exe")
    calls = []

    def fake_run(args, timeout):
        calls.append(args)
        if "--vpk_list" in args:
            return "a/b.txt CRC:00 size:42\n"
        out_dir = Path(args[args.index("-o") + 1])
        target = out_dir / "a/b.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("fallback text", encoding="utf-8")
        return ""

    monkeypatch.setattr(conv, "_run", fake_run)
    assert conv.list_package(fake_pkg) == [converter.PackageEntry("a/b.txt", 42)]
    assert conv.read_text(fake_pkg, "a/b.txt", tmp_path / "work") == "fallback text"
    assert len(calls) == 2


def test_export_textures_batch_uses_single_cli_call_and_reuses_cache(tmp_path, monkeypatch):
    conv = converter.Converter(tmp_path / "missing.exe")
    pkg = tmp_path / "pak01_dir.vpk"
    tex_root = tmp_path / "textures"

    def out_dir_fn(p: str) -> Path:
        return tex_root / p.replace("/", "__")

    def suffix_fn(p: str) -> str:
        return ".exr" if "_pfm_" in p else ".png"

    # Pre-populate one cached texture
    cached_path = "materials/cached_tga.vtex_c"
    cached_file = converter.exported_path(out_dir_fn(cached_path), cached_path, ".png")
    cached_file.parent.mkdir(parents=True, exist_ok=True)
    cached_file.write_bytes(b"cached")

    cli_calls = []

    def fake_run(args, timeout):
        cli_calls.append(args)
        staging = Path(args[args.index("-o") + 1])
        requested = args[args.index("-f") + 1].split(",")
        for rel in requested:
            target = converter.exported_path(staging, rel, suffix_fn(rel))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"decoded:" + rel.encode("utf-8"))
        return ""

    monkeypatch.setattr(conv, "_run", fake_run)

    paths = [
        cached_path,
        "materials/a_tga.vtex_c",
        "materials/b_pfm_tga.vtex_c",
        "materials/a_tga.vtex_c",  # duplicate
    ]
    result = conv.export_textures_batch(pkg, paths, out_dir_fn, suffix_fn, threads=4)

    assert len(cli_calls) == 1
    assert "--threads" in cli_calls[0]
    assert cli_calls[0][cli_calls[0].index("--threads") + 1] == "4"
    assert cli_calls[0][cli_calls[0].index("-f") + 1] == "materials/a_tga.vtex_c,materials/b_pfm_tga.vtex_c"
    assert result[cached_path] == cached_file
    assert result["materials/a_tga.vtex_c"].read_bytes() == b"decoded:materials/a_tga.vtex_c"
    assert result["materials/b_pfm_tga.vtex_c"].suffix == ".exr"

    # Second call hits cache for all textures with zero CLI calls
    result2 = conv.export_textures_batch(pkg, paths, out_dir_fn, suffix_fn, threads=4)
    assert len(cli_calls) == 1
    assert result2 == result


def test_vpk_rejects_truncated_preload_bytes(tmp_path):
    # Entry claims preload_bytes=5000 but only 5 bytes remain in the directory tree.
    tree = (
        b"txt\x00 \x00foo\x00"
        + struct.pack("<IHHIIH", 0, 5000, vpk.VPK_INLINE_ARCHIVE, 0, 0, vpk.VPK_ENTRY_TERMINATOR)
        + b"12345"
    )
    pkg = tmp_path / "bad_preload_dir.vpk"
    pkg.write_bytes(struct.pack("<III", vpk.VPK_MAGIC, 1, len(tree)) + tree)

    vpk.clear_cache()
    with pytest.raises(vpk.VpkError):
        vpk.list_entries(pkg)
    with pytest.raises(vpk.VpkError):
        vpk.read_bytes(pkg, "foo.txt")


def test_vpk_cache_is_thread_safe(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    pkg = _build_vpk(
        tmp_path,
        version=2,
        files={
            f"dir/file_{i}.txt": (b"pre-", f"body-{i}".encode("ascii"), True)
            for i in range(16)
        },
    )
    vpk.clear_cache()

    def worker(idx: int):
        entries = vpk.list_entries(pkg)
        assert len(entries) == 16
        rel = f"dir/file_{idx % 16}.txt"
        assert vpk.read_bytes(pkg, rel) == f"pre-body-{idx % 16}".encode("ascii")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(worker, range(64)))
