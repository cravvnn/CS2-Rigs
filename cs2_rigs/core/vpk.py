"""Pure-Python reader for Valve VPK v1 and v2 packages. No Blender imports here."""

from __future__ import annotations

import os
import struct
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

VPK_MAGIC = 0x55AA1234
VPK_INLINE_ARCHIVE = 0x7FFF
VPK_ENTRY_TERMINATOR = 0xFFFF

_HEADER_V1 = struct.Struct("<III")
_HEADER_V2 = struct.Struct("<IIIIIII")
_ENTRY = struct.Struct("<IHHIIH")
_ENTRY_LIST = struct.Struct("<H6xIH")
_PRELOAD = struct.Struct("<H")

_CACHE_LIMIT = 4


class VpkError(RuntimeError):
    """Raised when a VPK file is malformed or an entry cannot be read."""


class PackageEntry(NamedTuple):
    path: str
    size: int


VpkEntry = PackageEntry


@dataclass(frozen=True)
class _EntryLocation:
    archive_index: int
    entry_offset: int
    entry_length: int
    preload_offset: int
    preload_bytes: int


_CACHE_LOCK = threading.Lock()
# Keyed by (normcase(abspath), mtime_ns, file_size) -> list[PackageEntry]
_LISTING_CACHE: OrderedDict[tuple[str, int, int], list[PackageEntry]] = OrderedDict()
# Keyed by (normcase(abspath), mtime_ns, file_size) -> (data_offset, dict[rel_path_lower, _EntryLocation])
_LOCATION_CACHE: OrderedDict[tuple[str, int, int], tuple[int, dict[str, _EntryLocation]]] = OrderedDict()


def clear_cache() -> None:
    """Drop cached VPK listings and entry locations."""
    with _CACHE_LOCK:
        _LISTING_CACHE.clear()
        _LOCATION_CACHE.clear()


def _cache_key(path: Path) -> tuple[str, int, int]:
    st = path.stat()
    return (os.path.normcase(os.path.abspath(path)), st.st_mtime_ns, st.st_size)


def _read_header_and_tree(path: Path) -> tuple[int, bytes]:
    """Read the VPK v1/v2 header and directory tree bytes. Returns (data_offset, tree_bytes)."""
    with open(path, "rb") as handle:
        head = handle.read(12)
        if len(head) < 12:
            raise VpkError(f"{path.name} is too small to be a VPK package.")
        magic, version, tree_size = _HEADER_V1.unpack(head)
        if magic != VPK_MAGIC:
            raise VpkError(f"{path.name} is not a VPK package.")
        if version == 1:
            header_size = 12
        elif version == 2:
            extra = handle.read(16)
            if len(extra) < 16:
                raise VpkError(f"{path.name} has a truncated VPK v2 header.")
            header_size = 28
        else:
            raise VpkError(f"{path.name} uses unsupported VPK version {version}.")
        tree = handle.read(tree_size)
        if len(tree) < tree_size:
            raise VpkError(f"{path.name} has a truncated directory tree.")
        return header_size + tree_size, tree


def is_vpk(path: str | os.PathLike) -> bool:
    """True when `path` is an existing file starting with a valid VPK v1/v2 header."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(12)
    except OSError:
        return False
    if len(head) < 12:
        return False
    magic, version, _ = _HEADER_V1.unpack(head)
    return magic == VPK_MAGIC and version in (1, 2)


def _parse_listing(tree: bytes) -> list[PackageEntry]:
    entries: list[PackageEntry] = []
    append = entries.append
    entry_cls = PackageEntry
    tree_str = tree.decode("latin-1")
    find = tree_str.find
    unpack_list = _ENTRY_LIST.unpack_from
    term_val = VPK_ENTRY_TERMINATOR
    tree_len = len(tree_str)
    pos = 0

    while pos < tree_len:
        end = find("\x00", pos)
        if end < 0:
            raise VpkError("Unterminated extension string in VPK directory.")
        ext = tree_str[pos:end]
        pos = end + 1
        if not ext:
            break
        if ext == " ":
            ext_suffix = ""
        else:
            if not ext.isascii():
                ext = tree[pos - len(ext) - 1 : end].decode("utf-8", "replace")
            ext_suffix = "." + ext

        while pos < tree_len:
            end = find("\x00", pos)
            if end < 0:
                raise VpkError("Unterminated path string in VPK directory.")
            folder = tree_str[pos:end]
            pos = end + 1
            if not folder:
                break
            if folder == " ":
                prefix = ""
            else:
                if not folder.isascii():
                    folder = tree[pos - len(folder) - 1 : end].decode("utf-8", "replace")
                prefix = folder + "/"

            while pos < tree_len:
                end = find("\x00", pos)
                if end < 0:
                    raise VpkError("Unterminated filename string in VPK directory.")
                name = tree_str[pos:end]
                name_start = pos
                pos = end + 1
                if not name:
                    break
                if pos + 18 > tree_len:
                    raise VpkError("Truncated VPK directory entry.")
                preload_bytes, entry_length, terminator = unpack_list(tree, pos + 4)
                if terminator != term_val:
                    raise VpkError("Invalid VPK entry terminator.")
                if pos + 18 + preload_bytes > tree_len:
                    raise VpkError("Truncated VPK preload data.")
                pos += 18 + preload_bytes
                if not name.isascii():
                    name = tree[name_start:end].decode("utf-8", "replace")
                append(entry_cls(f"{prefix}{name}{ext_suffix}", preload_bytes + entry_length))

    return entries


def _filter_entries(entries: list[PackageEntry], path_filter: str, extensions: str) -> list[PackageEntry]:
    if not path_filter and not extensions:
        return list(entries)

    ext_set: tuple[str, ...] = ()
    if extensions:
        ext_set = tuple(
            "." + item.strip().lstrip(".").lower()
            for item in extensions.split(",")
            if item.strip()
        )

    filters: tuple[str, ...] = ()
    if path_filter:
        filters = tuple(
            item.strip().replace("\\", "/").lower()
            for item in path_filter.split(",")
            if item.strip()
        )

    out: list[PackageEntry] = []
    for entry in entries:
        low = entry.path.lower()
        if ext_set and not low.endswith(ext_set):
            continue
        if filters and not any(low.startswith(f) for f in filters):
            continue
        out.append(entry)
    return out


def list_entries(vpk_path: str | os.PathLike, path_filter: str = "", extensions: str = "") -> list[PackageEntry]:
    """List entries in a VPK v1/v2 package, optionally filtered by path prefix and extensions."""
    path = Path(vpk_path)
    try:
        key = _cache_key(path)
    except OSError as exc:
        raise VpkError(f"Could not access {path}: {exc}") from exc

    with _CACHE_LOCK:
        cached = _LISTING_CACHE.get(key)
        if cached is not None:
            _LISTING_CACHE.move_to_end(key)
    if cached is None:
        _, tree = _read_header_and_tree(path)
        parsed = _parse_listing(tree)
        with _CACHE_LOCK:
            cached = _LISTING_CACHE.get(key)
            if cached is None:
                _LISTING_CACHE[key] = parsed
                cached = parsed
                if len(_LISTING_CACHE) > _CACHE_LIMIT:
                    _LISTING_CACHE.popitem(last=False)
            else:
                _LISTING_CACHE.move_to_end(key)

    return _filter_entries(cached, path_filter, extensions)


def _split_rel_path(rel_path: str) -> tuple[bytes, bytes, bytes]:
    """Split a relative package path into (ext_bytes, folder_bytes, stem_bytes) in VPK format."""
    norm = rel_path.replace("\\", "/").strip("/")
    folder, sep, filename = norm.rpartition("/")
    folder_str = folder if sep else " "
    stem, dot, ext = filename.rpartition(".")
    if dot and stem:
        ext_str = ext
    else:
        stem = filename
        ext_str = " "
    return (
        ext_str.lower().encode("utf-8"),
        folder_str.lower().encode("utf-8"),
        stem.lower().encode("utf-8"),
    )


def _find_location(tree: bytes, header_size: int, rel_path: str) -> _EntryLocation | None:
    """Locate one entry in the VPK directory tree without decoding unrelated entries."""
    target_ext, target_folder, target_stem = _split_rel_path(rel_path)
    find = tree.find
    unpack_entry = _ENTRY.unpack_from
    unpack_preload = _PRELOAD.unpack_from
    tree_len = len(tree)
    pos = 0

    while pos < tree_len:
        end = find(b"\x00", pos)
        if end < 0:
            raise VpkError("Unterminated extension string in VPK directory.")
        ext_bytes = tree[pos:end]
        pos = end + 1
        if not ext_bytes:
            break
        ext_match = ext_bytes.lower() == target_ext

        while pos < tree_len:
            end = find(b"\x00", pos)
            if end < 0:
                raise VpkError("Unterminated path string in VPK directory.")
            folder_bytes = tree[pos:end]
            pos = end + 1
            if not folder_bytes:
                break
            folder_match = ext_match and folder_bytes.lower() == target_folder

            while pos < tree_len:
                end = find(b"\x00", pos)
                if end < 0:
                    raise VpkError("Unterminated filename string in VPK directory.")
                name_bytes = tree[pos:end]
                pos = end + 1
                if not name_bytes:
                    break
                if pos + 18 > tree_len:
                    raise VpkError("Truncated VPK directory entry.")
                if folder_match and name_bytes.lower() == target_stem:
                    _crc, preload_bytes, archive_index, entry_offset, entry_length, terminator = unpack_entry(tree, pos)
                    if terminator != VPK_ENTRY_TERMINATOR:
                        raise VpkError("Invalid VPK entry terminator.")
                    if pos + 18 + preload_bytes > tree_len:
                        raise VpkError("Truncated VPK preload data.")
                    return _EntryLocation(
                        archive_index=archive_index,
                        entry_offset=entry_offset,
                        entry_length=entry_length,
                        preload_offset=header_size + pos + 18,
                        preload_bytes=preload_bytes,
                    )
                preload_bytes = unpack_preload(tree, pos + 4)[0]
                if pos + 18 + preload_bytes > tree_len:
                    raise VpkError("Truncated VPK preload data.")
                pos += 18 + preload_bytes

    return None


def _archive_path(vpk_path: Path, archive_index: int) -> Path:
    name = vpk_path.name
    lower = name.lower()
    if lower.endswith("_dir.vpk"):
        prefix = name[:-8]
        return vpk_path.with_name(f"{prefix}_{archive_index:03d}.vpk")
    return vpk_path.with_name(f"{vpk_path.stem}_{archive_index:03d}{vpk_path.suffix}")


def read_bytes(vpk_path: str | os.PathLike, rel_path: str) -> bytes:
    """Read one file's raw bytes directly from a VPK v1/v2 package."""
    path = Path(vpk_path)
    norm_key = rel_path.replace("\\", "/").strip("/").lower()
    try:
        key = _cache_key(path)
    except OSError as exc:
        raise VpkError(f"Could not access {path}: {exc}") from exc

    with _CACHE_LOCK:
        cached = _LOCATION_CACHE.get(key)
        if cached is not None:
            _LOCATION_CACHE.move_to_end(key)
            data_offset, locations = cached
            loc = locations.get(norm_key)
        else:
            data_offset = -1
            loc = None

    if loc is None:
        data_offset, tree = _read_header_and_tree(path)
        header_size = data_offset - len(tree)
        loc = _find_location(tree, header_size, norm_key)
        if loc is None:
            raise FileNotFoundError(f"'{rel_path}' not found in {path.name}")
        with _CACHE_LOCK:
            existing = _LOCATION_CACHE.get(key)
            if existing is None:
                _LOCATION_CACHE[key] = (data_offset, {norm_key: loc})
                if len(_LOCATION_CACHE) > _CACHE_LIMIT:
                    _LOCATION_CACHE.popitem(last=False)
            else:
                existing[1].setdefault(norm_key, loc)
                _LOCATION_CACHE.move_to_end(key)

    parts: list[bytes] = []
    if loc.preload_bytes > 0:
        with open(path, "rb") as handle:
            handle.seek(loc.preload_offset)
            preload = handle.read(loc.preload_bytes)
        if len(preload) < loc.preload_bytes:
            raise VpkError(f"Truncated preload data for '{rel_path}' in {path.name}.")
        parts.append(preload)

    if loc.entry_length > 0:
        if loc.archive_index == VPK_INLINE_ARCHIVE:
            with open(path, "rb") as handle:
                handle.seek(data_offset + loc.entry_offset)
                chunk = handle.read(loc.entry_length)
        else:
            archive = _archive_path(path, loc.archive_index)
            with open(archive, "rb") as handle:
                handle.seek(loc.entry_offset)
                chunk = handle.read(loc.entry_length)
        if len(chunk) < loc.entry_length:
            raise VpkError(f"Truncated data for '{rel_path}' in {path.name}.")
        parts.append(chunk)

    return b"".join(parts) if len(parts) > 1 else (parts[0] if parts else b"")


def read_text(vpk_path: str | os.PathLike, rel_path: str, encoding: str = "utf-8-sig") -> str:
    """Read one UTF-8 text file directly from a VPK v1/v2 package."""
    return read_bytes(vpk_path, rel_path).decode(encoding, errors="replace")
